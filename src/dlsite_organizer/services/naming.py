"""Simple, filesystem-conscious work naming service.

The template language intentionally stays small: it is made up of named
placeholders and the existing ``[...]`` empty-group cleanup.  It never
evaluates Python expressions or delegates rendering to a general-purpose
template engine.
"""

from __future__ import annotations

import re
import string
from datetime import date
from typing import Any

from dlsite_organizer.domain.naming import is_valid_replacement, sanitize_windows_name
from dlsite_organizer.domain.work import Work

DEFAULT_NAMING_TEMPLATE = "[{workno}][{maker_name}]{title}"

# These are the tokens the Settings UI recommends for new templates.  The
# names follow the normalized Work contract where possible; ``cv``, ``tags``,
# ``age``, and ``language`` are deliberately user-facing formatter values.
CANONICAL_TEMPLATE_VARIABLES = (
    ("作品编号", "{workno}"),
    ("标题", "{title}"),
    ("社团", "{maker_name}"),
    ("社团ID", "{maker_id}"),
    ("系列", "{series_name}"),
    ("CV", "{cv}"),
    ("标签", "{tags}"),
    ("年龄", "{age}"),
    ("语言", "{language}"),
    ("发售日期", "{release_date}"),
)

# Public in v0.x/v1.0 configurations.  Keep accepting these tokens even
# though the Settings UI intentionally does not advertise them anymore.
LEGACY_TEMPLATE_ALIASES = (
    "rjcode",
    "work_name",
    "series",
    "cv_list",
    "cv_list_str",
    "tags_list",
    "tags_list_str",
    "age_category",
    "language_code",
)
_EMPTY_GROUP = re.compile(r"\[\s*\]")
_SPACES = re.compile(r"\s{2,}")
_WINDOWS_DATE_DIRECTIVES = frozenset("aAbBcdHIjmMpSUwWxXyYZ%")
_LANGUAGE_NAMES = {
    "JPN": "日语",
    "CHI_HANS": "简体中文",
    "CHI_HANT": "繁体中文",
    "ENG": "英语",
    "KOR": "韩语",
    "KO_KR": "韩语",
    "SPA": "西班牙语",
    "GER": "德语",
    "FRE": "法语",
    "IND": "印尼语",
    "ITA": "意大利语",
    "POR": "葡萄牙语",
    "SWE": "瑞典语",
    "THA": "泰语",
    "VIE": "越南语",
}


class NamingTemplateError(ValueError):
    """The naming template contains an unsupported field or invalid syntax."""


class NamingService:
    """Render a small set of Work fields and sanitize the result for Windows."""

    _SUPPORTED_FIELDS = frozenset(
        field[1:-1] for _, field in CANONICAL_TEMPLATE_VARIABLES
    ) | frozenset(LEGACY_TEMPLATE_ALIASES) | frozenset({"language_name"})
    _LEGACY_FIELDS = frozenset(
        {
            "work_name",
            "cv_list",
            "cv_list_str",
            "tags_list",
            "tags_list_str",
            "age_category",
        }
    )

    def __init__(
        self,
        template: str = DEFAULT_NAMING_TEMPLATE,
        *,
        cv_separator: str = ", ",
        cv_prefix: str = "",
        cv_suffix: str = "",
        tag_separator: str = ", ",
        max_tags: int = 0,
        age_unknown: str = "",
        hide_general_age: bool = False,
        date_format: str = "%Y-%m-%d",
        illegal_char_replacement: str = "_",
    ) -> None:
        self.configure(
            template=template,
            cv_separator=cv_separator,
            cv_prefix=cv_prefix,
            cv_suffix=cv_suffix,
            tag_separator=tag_separator,
            max_tags=max_tags,
            age_unknown=age_unknown,
            hide_general_age=hide_general_age,
            date_format=date_format,
            illegal_char_replacement=illegal_char_replacement,
        )

    @property
    def template(self) -> str:
        return self._template

    def configure(
        self,
        *,
        template: str,
        cv_separator: str = ", ",
        cv_prefix: str = "",
        cv_suffix: str = "",
        tag_separator: str = ", ",
        max_tags: int = 0,
        age_unknown: str = "",
        hide_general_age: bool = False,
        date_format: str = "%Y-%m-%d",
        illegal_char_replacement: str = "_",
    ) -> None:
        """Validate all naming options, then replace the live configuration.

        Validation happens before any instance attribute is changed so a bad
        Settings edit cannot leave a partially updated renderer in memory.
        """
        fields = self.template_fields(template)
        if max_tags < 0:
            raise NamingTemplateError("标签数量不能为负数。")
        validate_replacement(illegal_char_replacement)
        validate_date_format(date_format)
        self._template = template
        self._cv_separator = cv_separator
        self._cv_prefix = cv_prefix
        self._cv_suffix = cv_suffix
        self._tag_separator = tag_separator
        self._max_tags = max_tags
        self._age_unknown = age_unknown
        self._hide_general_age = hide_general_age
        self._date_format = date_format
        self._illegal_char_replacement = illegal_char_replacement
        self._fields = fields
        self._uses_legacy_fields = not fields.isdisjoint(self._LEGACY_FIELDS)

    def apply_settings(self, settings: Any) -> None:
        """Apply the naming portion of an AppSettings-like object."""
        self.configure(
            template=settings.naming_template,
            cv_separator=settings.cv_separator,
            cv_prefix=settings.cv_prefix,
            cv_suffix=settings.cv_suffix,
            tag_separator=settings.tag_separator,
            max_tags=settings.max_tags,
            hide_general_age=settings.hide_general_age,
            date_format=settings.date_format,
            illegal_char_replacement=settings.illegal_char_replacement,
        )

    def format(self, work: Work) -> str:
        """Return a formatted name with absent values omitted predictably."""
        names = self._fields
        fields = {
            "workno": work.workno,
            "title": work.title,
            "maker_id": work.maker_id or "",
            "maker_name": work.maker_name or "",
            "series_name": work.series_name or "",
        }
        # Bulk previews usually use only the basic fields. In particular, avoid
        # a Windows strftime call for every work unless the date is requested.
        if "release_date" in names:
            fields["release_date"] = _date_text(work.release_date, self._date_format)
        if "cv" in names:
            cvs = self._cv_separator.join(work.cvs)
            fields["cv"] = f"{self._cv_prefix}{cvs}{self._cv_suffix}" if cvs else ""
        if "tags" in names:
            tags = work.tags[: self._max_tags] if self._max_tags else work.tags
            fields["tags"] = self._tag_separator.join(tags)
        if "age" in names:
            age = _age_text(work.age_category, hide_general=self._hide_general_age)
            fields["age"] = self._age_unknown if age is None else age
        if "language" in names or "language_code" in names or "language_name" in names:
            code = _language_code(work.language)
            name = language_name(code)
            fields["language"] = code if self._uses_legacy_fields else name
            fields["language_name"] = name
            fields["language_code"] = code
        if "rjcode" in names:
            fields["rjcode"] = work.workno
        if "series" in names:
            fields["series"] = fields["series_name"]
        if self._uses_legacy_fields:
            fields["work_name"] = work.title
            fields["cv_list"] = fields["cv_list_str"] = ", ".join(work.cvs)
            fields["tags_list"] = fields["tags_list_str"] = ", ".join(work.tags)
            fields["age_category"] = work.age_category.value
        try:
            rendered = self._template.format_map(fields)
        except (KeyError, ValueError) as exc:
            raise NamingTemplateError("无法应用命名模板。") from exc
        rendered = _EMPTY_GROUP.sub("", rendered)
        rendered = _SPACES.sub(" ", rendered).strip()
        return sanitize_windows_name(rendered, replacement=self._illegal_char_replacement)

    @classmethod
    def template_fields(cls, template: str) -> frozenset[str]:
        """Validate and collect the placeholders for this configuration."""
        if not template.strip():
            raise NamingTemplateError("命名模板不能为空。")
        try:
            parts = tuple(string.Formatter().parse(template))
        except ValueError as exc:
            raise NamingTemplateError("请检查命名模板中的花括号。") from exc
        fields = set()
        for _, name, spec, conversion in parts:
            if name is None:
                continue
            if not name or spec or conversion or any(char in name for char in ".[]"):
                raise NamingTemplateError("模板只支持简单的 {变量名} 占位符。")
            fields.add(name)
        unsupported = fields - cls._SUPPORTED_FIELDS
        if unsupported:
            raise NamingTemplateError(f"不支持的命名字段：{', '.join(sorted(unsupported))}")
        return frozenset(fields)


def _date_text(value: date | None, date_format: str = "%Y-%m-%d") -> str:
    return value.strftime(date_format) if value else ""


def _age_text(value: Any, *, hide_general: bool) -> str | None:
    normalized = getattr(value, "value", value)
    if normalized == "general":
        return "" if hide_general else "全年龄"
    if normalized == "r15":
        return "R15"
    if normalized == "r18":
        return "R18"
    return None


def language_name(code: str) -> str:
    """Use the same language names for the desktop and folder templates."""
    return _LANGUAGE_NAMES.get(code, code)


def _language_code(value: Any) -> str:
    if value is None:
        return ""
    return str(getattr(value, "value", value))


def validate_replacement(value: str) -> None:
    if not is_valid_replacement(value):
        raise NamingTemplateError("请输入一个可用于文件名的替换字符。")


def validate_date_format(value: str) -> None:
    if not value.strip():
        raise NamingTemplateError("日期格式不能为空。")
    for match in re.finditer(r"%(.)?", value, re.DOTALL):
        if match.group(1) is None:
            raise NamingTemplateError("日期格式末尾缺少指令。用 %% 表示百分号。")
        if match.group(1) not in _WINDOWS_DATE_DIRECTIVES:
            raise NamingTemplateError(f"不支持的日期格式指令：%{match.group(1)}")
