"""Graphical settings editor backed by the application settings schema."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from PySide6.QtCore import Qt, QUrl, Signal, Slot
from PySide6.QtGui import (
    QDesktopServices,
    QKeySequence,
    QResizeEvent,
    QShortcut,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from dlsite_organizer.app.settings import (
    AppSettings,
    SettingsError,
    SettingsService,
    StartupMode,
    default_logs_path,
)
from dlsite_organizer.domain.bonus import MAX_BONUS_DATE_TOLERANCE_DAYS
from dlsite_organizer.domain.work import AgeCategory, Work, WorkLanguage
from dlsite_organizer.services.explorer_integration import (
    ExplorerIntegrationError,
    ExplorerIntegrationService,
    ExplorerRegistration,
    ExplorerRegistrationState,
)
from dlsite_organizer.services.naming import (
    CANONICAL_TEMPLATE_VARIABLES,
    NamingService,
    NamingTemplateError,
)
from dlsite_organizer.ui.confirmations import confirm_action
from dlsite_organizer.ui.theme import ButtonRole, set_button_role
from dlsite_organizer.ui.theme.tokens import LIGHT_COLORS, Geometry
from dlsite_organizer.ui.widgets.constrained_content import (
    ConstrainedContent,
    ContentAlignment,
)
from dlsite_organizer.ui.widgets.page_header import PageHeader, PageLayout
from dlsite_organizer.ui.widgets.settings_controls import (
    SettingsComboBox,
    SettingsSpinBox,
    StartupModeOption,
)
from dlsite_organizer.ui.widgets.wrapped_text import WrappedText

_SAMPLE_WORK = Work(
    workno="RJ01234567",
    title="海辺の図書室",
    maker_id="RG00001",
    maker_name="雨音レコード",
    series_name="夜の音だより",
    cvs=["朝霧なぎ", "汐見つき"],
    tags=["日常", "癒し", "ASMR"],
    age_category=AgeCategory.GENERAL,
    language=WorkLanguage.JPN,
    release_date=date(2026, 8, 31),
)
_SPARSE_WORK = Work(workno="BJ01234568", title="花と月とプラネタリウム")
_VALIDATION_MESSAGES = {
    "timeout_seconds": "请求超时应大于 0 且不超过 120 秒。",
    "ttl_hours": "缓存有效期应大于 0 小时。",
    "section": "分区只能使用小写字母、数字、下划线和连字符。",
}


class SettingsPage(QWidget):
    """Edit settings in memory, preview safely, and save with one action."""

    settings_saved = Signal(object)

    _LOCALES = (
        ("日本語", "ja_jp"),
        ("English", "en_us"),
        ("简体中文", "zh_cn"),
        ("繁體中文", "zh_tw"),
        ("한국어", "ko_kr"),
    )
    _VARIABLES = CANONICAL_TEMPLATE_VARIABLES

    def __init__(
        self,
        settings_service: SettingsService,
        parent: QWidget | None = None,
        *,
        explorer_integration_service: ExplorerIntegrationService | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings_service = settings_service
        self._explorer_integration_service = (
            explorer_integration_service or ExplorerIntegrationService()
        )
        settings_service.subscribe(self._load_settings)
        self._build_ui()
        self._load_settings(settings_service.settings)
        self.refresh_explorer_registration()

    def _build_ui(self) -> None:
        self.setStyleSheet(
            f"""
            QLineEdit, QComboBox, QSpinBox {{
                min-height: 26px;
                padding: 4px 8px;
            }}
            QComboBox::drop-down {{
                subcontrol-origin: padding;
                subcontrol-position: top right;
                width: 26px;
                border: 0;
                background: transparent;
            }}
            QComboBox::drop-down:hover {{
                background: {LIGHT_COLORS.surface_secondary};
                border-radius: 4px;
            }}
            QComboBox::down-arrow, QSpinBox::up-arrow, QSpinBox::down-arrow {{
                image: none;
                width: 0;
                height: 0;
            }}
            QSpinBox::up-button, QSpinBox::down-button {{
                subcontrol-origin: padding;
                width: 26px;
                margin: 2px;
                border: 0;
                background: transparent;
            }}
            QSpinBox::up-button {{ subcontrol-position: top right; }}
            QSpinBox::down-button {{ subcontrol-position: bottom right; }}
            QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
                background: {LIGHT_COLORS.surface_secondary};
                border-radius: 4px;
            }}
            QSpinBox::up-button:pressed, QSpinBox::down-button:pressed {{
                background: {LIGHT_COLORS.selection};
                border-radius: 4px;
            }}
            QSpinBox::up-button:disabled, QSpinBox::down-button:disabled,
            QSpinBox::up-button:off, QSpinBox::down-button:off {{
                background: transparent;
            }}
            """
        )
        layout = self._page_layout = PageLayout(self)
        self.tabs = QTabBar()
        self.tabs.setObjectName("settingsTabs")
        self.tabs.setAccessibleName("设置分类")
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        for title in ("常规", "命名规则", "查询与缓存", "本地数据"):
            self.tabs.addTab(title)
        header = QHBoxLayout()
        header.setSpacing(24)
        header.addWidget(PageHeader("设置"))
        header.addWidget(self.tabs)
        header.addStretch(1)
        layout.addLayout(header)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QScrollArea.Shape.NoFrame)
        content = ConstrainedContent(1080, alignment=ContentAlignment.LEFT_BOUNDED_WORKSPACE)
        self.scroll_area.setAlignment(content.alignment.value | Qt.AlignmentFlag.AlignTop)
        self._cards: list[QVBoxLayout] = []
        self.quick_access_box = self._general_section()
        self.naming_box = self._naming_section()
        self.query_box = self._query_section()
        self.data_box = self._data_section()
        self._sections = (self.quick_access_box, self.naming_box, self.query_box, self.data_box)
        for index, section in enumerate(self._sections):
            content.content_layout.addWidget(section)
            section.setVisible(index == self.tabs.currentIndex())
        content.content_layout.addStretch(1)
        self.scroll_area.setWidget(content)
        layout.addWidget(self.scroll_area, 1)
        self.tabs.currentChanged.connect(self._change_tab)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.reset_button = QPushButton("恢复默认")
        set_button_role(self.reset_button, ButtonRole.QUIET)
        self.settings_status_label = _label("", "statusLabel")
        self.settings_status_label.setWordWrap(True)
        self.discard_button = QPushButton("放弃更改")
        self.discard_button.hide()
        set_button_role(self.discard_button, ButtonRole.QUIET)
        self.save_button = QPushButton("保存设置")
        self.save_button.setToolTip("保存设置 (Ctrl+S)")
        self.save_button.setObjectName("primaryButton")
        self.save_button.setMinimumWidth(104)
        set_button_role(self.save_button, ButtonRole.PRIMARY)
        actions.addWidget(self.reset_button)
        actions.addWidget(self.settings_status_label, 1)
        actions.addWidget(self.discard_button)
        actions.addWidget(self.save_button)
        layout.addLayout(actions)
        self.save_button.clicked.connect(self.save_settings)
        self.discard_button.clicked.connect(self._discard_changes)
        self.reset_button.clicked.connect(self.reset_defaults)
        QShortcut(QKeySequence.StandardKey.Save, self, self.save_settings)
        self._wire_fields()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._page_layout.set_compact(self.height() < Geometry.COMPACT_PAGE_HEIGHT)
        short = self.height() < Geometry.SHORT_PAGE_HEIGHT
        for card in self._cards:
            card.setContentsMargins(*(14, 7, 14, 7) if short else (18, 14, 18, 16))
            card.setSpacing(6 if short else 10)
        pad = 4 if short else 9
        self._sample_layout.setContentsMargins(12, pad, 12, pad)

    def _card(self) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("resultCard")
        layout = QVBoxLayout(card)
        self._cards.append(layout)
        return card, layout

    @Slot(int)
    def _change_tab(self, index: int) -> None:
        for number, section in enumerate(self._sections):
            section.setVisible(number == index)
        self.scroll_area.verticalScrollBar().setValue(0)
        if self.template_error_label.toPlainText():
            self._show_draft_status()

    def _general_section(self) -> QWidget:
        panel, layout = _column()
        layout.addWidget(_label("启动时打开", "sectionLabel"))
        options = QHBoxLayout()
        options.setSpacing(12)
        self.startup_modes = QButtonGroup(self)
        self.light_mode = StartupModeOption(StartupMode.LIGHTWEIGHT)
        self.full_mode = StartupModeOption(StartupMode.FULL)
        for button in (self.light_mode, self.full_mode):
            self.startup_modes.addButton(button)
            options.addWidget(button, 1)
        layout.addLayout(options)
        self.explorer_box, explorer = self._card()
        heading = QHBoxLayout()
        heading.setSpacing(10)
        heading.addWidget(_label("资源管理器右键菜单", "sectionLabel"))
        self.explorer_status_label = _label("", "explorerRegistrationStatus")
        heading.addWidget(self.explorer_status_label, 0, Qt.AlignmentFlag.AlignVCenter)
        heading.addStretch(1)
        self.register_explorer_button = QPushButton("添加到右键菜单")
        self.register_explorer_button.setObjectName("registerExplorerButton")
        set_button_role(self.register_explorer_button, ButtonRole.SECONDARY)
        self.remove_explorer_button = QPushButton("移除")
        self.remove_explorer_button.setObjectName("removeExplorerButton")
        set_button_role(self.remove_explorer_button, ButtonRole.DANGER)
        heading.addWidget(self.register_explorer_button)
        heading.addWidget(self.remove_explorer_button)
        explorer.addLayout(heading)
        self.explorer_help = _label("选中一个或多个作品文件夹，右键直接重命名。")
        self.explorer_help.setWordWrap(True)
        explorer.addWidget(self.explorer_help)
        self.explorer_path_label = WrappedText("explorerRegistrationPath")
        explorer.addWidget(self.explorer_path_label)
        self.explorer_auto_wake = QCheckBox("从右键菜单重命名时显示窗口")
        explorer.addWidget(self.explorer_auto_wake)
        self.explorer_feedback_label = _label("", "statusLabel")
        self.explorer_feedback_label.setWordWrap(True)
        self.explorer_feedback_label.hide()
        explorer.addWidget(self.explorer_feedback_label)
        self.register_explorer_button.clicked.connect(self.register_explorer_integration)
        self.remove_explorer_button.clicked.connect(self.remove_explorer_integration)
        layout.addWidget(self.explorer_box)
        return panel

    def _naming_section(self) -> QWidget:
        panel, layout = _column()
        self.template_input = _input("namingTemplateInput", "命名模板")
        self.template_input.setPlaceholderText("[{workno}][{maker_name}]{title}")
        self.template_input.setToolTip("方括号内的字段为空时，自动省略这对括号。")
        naming, form = self._card()
        form.addWidget(_label("命名模板", "sectionLabel"))
        form.addWidget(self.template_input)
        variables = QGridLayout()
        variables.setHorizontalSpacing(8)
        variables.setVerticalSpacing(6)
        self.template_variable_buttons: dict[str, QPushButton] = {}
        for index, (label, variable) in enumerate(self._VARIABLES):
            button = QPushButton(f"＋ {label}")
            button.setObjectName("templateVariableButton")
            button.setToolTip(f"插入 {variable}")
            button.setAccessibleName(f"插入{label} {variable}")
            button.clicked.connect(
                lambda _checked=False, value=variable: self._insert_variable(value)
            )
            variables.addWidget(button, index // 5, index % 5)
            self.template_variable_buttons[variable] = button
        form.addLayout(variables)

        preview = QFrame()
        preview.setObjectName("namePreview")
        sample = self._sample_layout = QHBoxLayout(preview)
        sample.setSpacing(10)
        self.sample_choice = SettingsComboBox()
        self.sample_choice.setObjectName("sampleChoice")
        self.sample_choice.setAccessibleName("命名预览样本")
        self.sample_choice.addItem("示例作品", _SAMPLE_WORK)
        self.sample_choice.addItem("缺少部分信息", _SPARSE_WORK)
        sample.addWidget(self.sample_choice)
        self.preview_label = WrappedText("settingsPreviewLabel")
        self.preview_label.setAccessibleName("名称预览")
        sample.addWidget(self.preview_label, 1)
        self.template_error_label = WrappedText("settingsErrorLabel")
        sample.addWidget(self.template_error_label, 1)
        self.sample_choice.currentIndexChanged.connect(self._refresh_preview)
        form.addWidget(preview)
        layout.addWidget(naming)

        format_card, format_layout = self._card()
        heading = QHBoxLayout()
        heading.addWidget(_label("字段格式", "sectionLabel"), 1)
        self.hide_general_age = QCheckBox("隐藏「全年龄」标签")
        heading.addWidget(self.hide_general_age)
        format_layout.addLayout(heading)
        fields = QGridLayout()
        fields.setVerticalSpacing(8)
        fields.setHorizontalSpacing(12)
        self.date_format_input = _input("dateFormatInput", "日期格式")
        self.date_format_input.setToolTip("例如 %Y-%m-%d 或 %Y%m%d")
        self.illegal_replacement_input = _input("illegalReplacementInput", "非法字符替换为")
        self.illegal_replacement_input.setMaxLength(1)
        self.illegal_replacement_input.setToolTip("替换 Windows 文件名中不能使用的字符")
        self.cv_separator_input = _input("cvSeparatorInput", "CV 分隔符")
        self.cv_prefix_input = _input("cvPrefixInput", "CV 前缀")
        self.cv_suffix_input = _input("cvSuffixInput", "CV 后缀")
        self.tag_separator_input = _input("tagSeparatorInput", "标签分隔符")
        self.max_tags_input = SettingsSpinBox()
        self.max_tags_input.setObjectName("maxTagsInput")
        self.max_tags_input.setRange(0, 100)
        self.max_tags_input.setSpecialValueText("不限")
        self.max_tags_input.setAccessibleName("标签上限")
        self.max_tags_input.setToolTip("按 DLsite 上的顺序保留前几个标签")
        for index, field in enumerate(
            (
                self.date_format_input,
                self.illegal_replacement_input,
                self.tag_separator_input,
                self.max_tags_input,
            )
        ):
            row, column = divmod(index, 2)
            caption = _label(field.accessibleName())
            caption.setBuddy(field)
            fields.addWidget(caption, row, 2 * column)
            fields.addWidget(field, row, 2 * column + 1)
        fields.setColumnStretch(1, 1)
        fields.setColumnStretch(3, 1)
        format_layout.addLayout(fields)
        cv_fields = QHBoxLayout()
        cv_fields.setSpacing(12)
        for field in (self.cv_prefix_input, self.cv_separator_input, self.cv_suffix_input):
            caption = _label(field.accessibleName())
            caption.setBuddy(field)
            if field is self.cv_prefix_input:
                fields.addWidget(caption, 2, 0)
            else:
                cv_fields.addWidget(caption)
            cv_fields.addWidget(field, 1)
        fields.addLayout(cv_fields, 2, 1, 1, 3)
        layout.addWidget(format_card)
        return panel

    def _query_section(self) -> QWidget:
        panel, layout = _column()
        query, form = self._card()
        form.addWidget(_label("作品信息", "sectionLabel"))
        self.metadata_locale_input = SettingsComboBox()
        self.metadata_locale_input.setObjectName("metadataLocaleInput")
        self.metadata_locale_input.setAccessibleName("作品信息语言")
        for label, code in self._LOCALES:
            self.metadata_locale_input.addItem(label, code)
        self.metadata_locale_input.setToolTip("切换语言后，按 F5 重新获取当前作品的信息。")
        self.bonus_date_tolerance_input = SettingsSpinBox()
        self.bonus_date_tolerance_input.setRange(0, MAX_BONUS_DATE_TOLERANCE_DAYS)
        self.bonus_date_tolerance_input.setSuffix(" 天")
        self.bonus_date_tolerance_input.setAccessibleName("特典登记日允许相差")
        self.bonus_date_tolerance_input.setToolTip("填 0 只匹配同日登记的候选作品。")
        preferences = QGridLayout()
        preferences.setHorizontalSpacing(12)
        preferences.addWidget(_label("作品信息语言"), 0, 0)
        preferences.addWidget(self.metadata_locale_input, 0, 1)
        preferences.addWidget(_label("特典登记日允许相差"), 0, 2)
        preferences.addWidget(self.bonus_date_tolerance_input, 0, 3)
        preferences.setColumnStretch(1, 1)
        preferences.setColumnStretch(3, 1)
        form.addLayout(preferences)
        layout.addWidget(query)

        cache, options = self._card()
        self.cache_enabled = QCheckBox("缓存作品信息")
        self.cache_enabled.setObjectName("cacheEnabledInput")
        ttl, self.cache_ttl_input = self._numeric_setting_row("cacheTtlInput", "小时")
        self.cache_ttl_input.setAccessibleName("缓存有效期")
        header = QHBoxLayout()
        header.addWidget(_label("本地缓存", "sectionLabel"))
        header.addStretch(1)
        header.addWidget(_label("有效期"))
        header.addWidget(ttl)
        options.addLayout(header)
        options.addWidget(self.cache_enabled)
        self.allow_stale_input = QCheckBox("网络出错时使用已过期的缓存")
        self.save_bonus_scan_metadata = QCheckBox("保留搜索特典时获取的作品信息")
        self.save_bonus_scan_metadata.setObjectName("saveBonusScanMetadataInput")
        options.addWidget(self.allow_stale_input)
        options.addWidget(self.save_bonus_scan_metadata)
        self.cache_enabled.toggled.connect(self._update_cache_controls)
        layout.addWidget(cache)

        network, connection = self._card()
        timeout, self.timeout_input = self._numeric_setting_row("timeoutInput", "秒")
        self.timeout_input.setAccessibleName("请求超时")
        self.timeout_input.setToolTip("大于 0，最长 120 秒")
        row = QHBoxLayout()
        row.addWidget(_label("网络", "sectionLabel"))
        row.addStretch(1)
        row.addWidget(_label("请求超时"))
        row.addWidget(timeout)
        connection.addLayout(row)
        self.provider_section_input = _input("providerSectionInput", "站点分区")
        self.provider_section_input.setPlaceholderText("maniax")
        self.base_url_input = _input("providerBaseUrlInput", "站点地址")
        self.base_url_input.setPlaceholderText("https://www.dlsite.com")
        route = QGridLayout()
        route.setHorizontalSpacing(12)
        route.addWidget(_label("站点地址"), 0, 0)
        route.addWidget(self.base_url_input, 0, 1)
        route.addWidget(_label("分区"), 0, 2)
        route.addWidget(self.provider_section_input, 0, 3)
        route.setColumnStretch(1, 3)
        route.setColumnStretch(3, 1)
        connection.addLayout(route)
        connection.addWidget(_label("站点地址和分区在重启后生效。"))
        layout.addWidget(network)
        return panel

    def _data_section(self) -> QWidget:
        panel, layout = _column()
        config, self.config_path_label, self.open_config_button = self._path_row(
            self._settings_service.config_path, "配置文件"
        )
        database, self.database_path_label, self.open_database_button = self._path_row(
            self._settings_service.settings.database_path,
            "作品缓存与重命名历史",
            path_getter=lambda: self._settings_service.settings.database_path,
        )
        logs, self.logs_path_label, self.open_logs_button = self._path_row(
            default_logs_path(), "运行日志"
        )
        for row in (config, database, logs):
            layout.addWidget(row)
        return panel

    def _path_row(
        self,
        path: Path,
        title: str,
        *,
        path_getter: Callable[[], Path] | None = None,
    ) -> tuple[QWidget, WrappedText, QPushButton]:
        row, layout = self._card()
        header = QHBoxLayout()
        header.addWidget(_label(title, "sectionLabel"))
        header.addStretch(1)
        button = QPushButton("打开文件夹")
        button.setObjectName("openPathButton")
        button.setAccessibleName(f"打开{title}所在文件夹")
        set_button_role(button, ButtonRole.QUIET)
        get_path = path_getter or (lambda: path)
        button.clicked.connect(lambda _checked=False: self._open_path(get_path()))
        header.addWidget(button)
        layout.addLayout(header)
        path_label = WrappedText("pathLabel", str(path))
        path_label.setAccessibleName(title)
        layout.addWidget(path_label)
        return row, path_label, button

    @staticmethod
    def _numeric_setting_row(object_name: str, unit: str) -> tuple[QWidget, QLineEdit]:
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        field = QLineEdit()
        field.setObjectName(object_name)
        field.setAlignment(Qt.AlignmentFlag.AlignRight)
        field.setFixedWidth(130)
        unit_label = _label(unit)
        unit_label.setObjectName(f"{object_name}Unit")
        unit_label.setMinimumWidth(unit_label.fontMetrics().horizontalAdvance("小时") + 2)
        row_layout.addWidget(field)
        row_layout.addWidget(unit_label)
        return row, field

    def _update_cache_controls(self, enabled: bool) -> None:
        self.allow_stale_input.setEnabled(enabled)
        self.save_bonus_scan_metadata.setEnabled(enabled)
        self.cache_ttl_input.setEnabled(enabled)

    def _wire_fields(self) -> None:
        self._loading = False
        self.startup_modes.buttonClicked.connect(self._show_draft_status)
        for field in (
            self.template_input,
            self.date_format_input,
            self.illegal_replacement_input,
            self.cv_separator_input,
            self.cv_prefix_input,
            self.cv_suffix_input,
            self.tag_separator_input,
        ):
            field.textChanged.connect(self._naming_edited)
        self.max_tags_input.valueChanged.connect(self._naming_edited)
        self.hide_general_age.toggled.connect(self._naming_edited)
        for field in (
            self.provider_section_input,
            self.base_url_input,
            self.cache_ttl_input,
            self.timeout_input,
        ):
            field.textChanged.connect(self._show_draft_status)
        for toggle in (
            self.explorer_auto_wake,
            self.cache_enabled,
            self.allow_stale_input,
            self.save_bonus_scan_metadata,
        ):
            toggle.toggled.connect(self._show_draft_status)
        self.metadata_locale_input.currentIndexChanged.connect(self._show_draft_status)
        self.bonus_date_tolerance_input.valueChanged.connect(self._show_draft_status)

    def _load_settings(self, settings: AppSettings, *, draft: bool = False) -> None:
        self._loading = True
        try:
            self._populate(settings)
        finally:
            self._loading = False
        if not draft:
            self._saved_values = self._collect_values()
        self._refresh_preview()
        self._show_draft_status()

    def _populate(self, settings: AppSettings) -> None:
        self.template_input.setText(settings.naming_template)
        self.date_format_input.setText(settings.date_format)
        self.illegal_replacement_input.setText(settings.illegal_char_replacement)
        self.hide_general_age.setChecked(settings.hide_general_age)
        self.cv_separator_input.setText(settings.cv_separator)
        self.cv_prefix_input.setText(settings.cv_prefix)
        self.cv_suffix_input.setText(settings.cv_suffix)
        self.tag_separator_input.setText(settings.tag_separator)
        self.max_tags_input.setValue(settings.max_tags)
        self.provider_section_input.setText(settings.provider.section)
        self.base_url_input.setText(settings.provider.base_url)
        self.metadata_locale_input.setCurrentIndex(
            self.metadata_locale_input.findData(settings.provider.metadata_locale)
        )
        self.cache_enabled.setChecked(settings.cache.enabled)
        self.cache_ttl_input.setText(_numeric_text(settings.cache.ttl_hours))
        self.allow_stale_input.setChecked(settings.cache.allow_stale_on_error)
        self.save_bonus_scan_metadata.setChecked(settings.cache.save_bonus_scan_metadata)
        self.explorer_auto_wake.setChecked(settings.explorer_auto_wake)
        self.bonus_date_tolerance_input.setValue(settings.bonus_date_tolerance_days)
        self._update_cache_controls(settings.cache.enabled)
        self.timeout_input.setText(_numeric_text(settings.provider.timeout_seconds))
        mode = self.full_mode if settings.startup_mode is StartupMode.FULL else self.light_mode
        mode.setChecked(True)
        self.database_path_label.setPlainText(str(settings.database_path))

    def set_preview_work(self, work: Work | None) -> None:
        """Offer the current lookup locally without changing the active template."""
        if self.sample_choice.count() > 2:
            if work is None:
                self.sample_choice.removeItem(2)
            else:
                self.sample_choice.setItemText(2, work.workno)
                self.sample_choice.setItemData(2, work)
        elif work is not None:
            self.sample_choice.addItem(work.workno, work)
        self._refresh_preview()

    def refresh_explorer_registration(self) -> ExplorerRegistration:
        registration = self._explorer_integration_service.inspect()
        self._render_explorer_registration(registration)
        return registration

    @Slot()
    def register_explorer_integration(self) -> None:
        self._change_explorer_registration(register=True)

    @Slot()
    def remove_explorer_integration(self) -> None:
        self._change_explorer_registration(register=False)

    def _change_explorer_registration(self, *, register: bool) -> None:
        integration = self._explorer_integration_service
        try:
            registration = (
                integration.register_current_executable() if register else integration.unregister()
            )
        except ExplorerIntegrationError as exc:
            self.refresh_explorer_registration()
            _set_status(self.explorer_feedback_label, exc.user_message, "error")
            self.explorer_feedback_label.show()
            return
        self._render_explorer_registration(registration)

    def _render_explorer_registration(self, registration: ExplorerRegistration) -> None:
        state = registration.state
        standby = state is ExplorerRegistrationState.ABSENT
        current = state is ExplorerRegistrationState.CURRENT
        unsupported = state is ExplorerRegistrationState.UNSUPPORTED
        error = state is ExplorerRegistrationState.ERROR
        labels = {
            ExplorerRegistrationState.ABSENT: "未添加",
            ExplorerRegistrationState.CURRENT: "已添加",
            ExplorerRegistrationState.LEGACY: "需要更新",
            ExplorerRegistrationState.STALE: "需要更新",
            ExplorerRegistrationState.UNSUPPORTED: "打包版可用",
            ExplorerRegistrationState.ERROR: "读取失败",
        }
        level = "success" if current else ("error" if error else "")
        _set_status(self.explorer_status_label, labels[state], level)
        self.explorer_feedback_label.hide()
        self.register_explorer_button.setText("添加到右键菜单" if standby else "更新")
        self.register_explorer_button.setVisible(not (unsupported or current))
        self.register_explorer_button.setEnabled(not unsupported)
        self.remove_explorer_button.setEnabled(not (unsupported or standby))
        self.remove_explorer_button.setVisible(not (unsupported or standby))
        self.explorer_auto_wake.setVisible(not unsupported)
        self.explorer_help.setText(
            "在发布版中，可从右键菜单直接重命名一个或多个作品文件夹。"
            if unsupported
            else "选中一个或多个作品文件夹，右键直接重命名。"
        )
        self.explorer_help.setToolTip("仅对当前 Windows 账户生效，部分系统需展开「显示更多选项」。")
        paths = []
        if registration.registered_executable is not None:
            paths.append(f"已添加的程序：{registration.registered_executable}")
        if registration.registered_helper is not None:
            paths.append(f"菜单组件：{registration.registered_helper}")
        if registration.current_executable is not None:
            paths.append(f"当前程序：{registration.current_executable}")
        if registration.error:
            paths.append(registration.error)
        details = "\n".join(paths)
        self.explorer_status_label.setToolTip(details)
        self.explorer_path_label.setPlainText(details)
        self.explorer_path_label.setVisible(
            bool(details) and not (current or standby or unsupported)
        )

    def _insert_variable(self, variable: str) -> None:
        self.template_input.insert(variable)
        self.template_input.setFocus()

    def _naming_values(self) -> dict[str, Any]:
        return {
            "cv_separator": self.cv_separator_input.text(),
            "cv_prefix": self.cv_prefix_input.text(),
            "cv_suffix": self.cv_suffix_input.text(),
            "tag_separator": self.tag_separator_input.text(),
            "max_tags": self.max_tags_input.value(),
            "hide_general_age": self.hide_general_age.isChecked(),
            "date_format": self.date_format_input.text(),
            "illegal_char_replacement": self.illegal_replacement_input.text(),
        }

    def _collect_values(self) -> dict[str, Any]:
        return {
            **self._naming_values(),
            "naming_template": self.template_input.text(),
            "startup_mode": StartupMode.FULL
            if self.full_mode.isChecked()
            else StartupMode.LIGHTWEIGHT,
            "explorer_auto_wake": self.explorer_auto_wake.isChecked(),
            "bonus_date_tolerance_days": self.bonus_date_tolerance_input.value(),
            "database_path": self._settings_service.settings.database_path,
            "provider": {
                "section": self.provider_section_input.text(),
                "base_url": self.base_url_input.text(),
                "timeout_seconds": self.timeout_input.text(),
                "metadata_locale": self.metadata_locale_input.currentData(),
            },
            "cache": {
                "enabled": self.cache_enabled.isChecked(),
                "ttl_hours": self.cache_ttl_input.text(),
                "allow_stale_on_error": self.allow_stale_input.isChecked(),
                "save_bonus_scan_metadata": self.save_bonus_scan_metadata.isChecked(),
            },
        }

    def _settings_from_widgets(self) -> AppSettings:
        return AppSettings.model_validate(self._collect_values())

    @Slot()
    def _naming_edited(self) -> None:
        if not self._loading:
            self._refresh_preview()
            self._show_draft_status()

    @Slot()
    def _refresh_preview(self) -> None:
        try:
            renderer = NamingService(self.template_input.text(), **self._naming_values())
            work = self.sample_choice.currentData()
            result = renderer.format(work)
        except NamingTemplateError as exc:
            self.preview_label.clear()
            self.template_error_label.setPlainText(str(exc))
        else:
            self.preview_label.setPlainText(result or "此示例没有可用的字段")
            self.template_error_label.clear()
        has_error = bool(self.template_error_label.toPlainText())
        self.template_error_label.setVisible(has_error)
        self.preview_label.setVisible(not has_error)
        self.save_button.setEnabled(not has_error)

    @Slot()
    def _show_draft_status(self) -> None:
        if self._loading:
            return
        dirty = self._collect_values() != self._saved_values
        self.discard_button.setVisible(dirty)
        if self.template_error_label.toPlainText():
            _set_status(self.settings_status_label, "请检查命名规则", "error")
        else:
            _set_status(self.settings_status_label, "更改尚未保存" if dirty else "")

    @Slot()
    def _discard_changes(self) -> None:
        self._load_settings(self._settings_service.settings)

    @Slot()
    def save_settings(self) -> None:
        try:
            settings = self._settings_from_widgets()
            saved = self._settings_service.save(settings)
        except ValidationError as exc:
            error = exc.errors(include_url=False)[0]
            name = error["loc"][-1]
            self._focus_error(name)
            message = _VALIDATION_MESSAGES.get(
                str(name), str(error["msg"]).removeprefix("Value error, ")
            )
            _set_status(self.settings_status_label, f"保存失败：{message}", "error")
            return
        except (SettingsError, OSError) as exc:
            _set_status(self.settings_status_label, f"保存失败：{exc}", "error")
            return
        _set_status(self.settings_status_label, "设置已保存", "success")
        self.settings_saved.emit(saved)

    def _focus_error(self, name: str | int) -> None:
        fields = {
            "naming_template": self.template_input,
            "date_format": self.date_format_input,
            "illegal_char_replacement": self.illegal_replacement_input,
            "section": self.provider_section_input,
            "base_url": self.base_url_input,
            "ttl_hours": self.cache_ttl_input,
            "timeout_seconds": self.timeout_input,
        }
        field = fields.get(str(name))
        if field is None:
            return
        self.tabs.setCurrentIndex(1 if self.naming_box.isAncestorOf(field) else 2)
        field.setEnabled(True)
        field.setFocus()
        field.selectAll()
        self.scroll_area.ensureWidgetVisible(field)

    @Slot()
    def reset_defaults(self) -> None:
        if confirm_action(
            self,
            "恢复默认设置",
            "用默认值替换当前设置？",
            action="恢复默认",
            context="保存后生效。",
        ):
            defaults = self._settings_service.defaults().model_copy(
                update={"database_path": self._settings_service.settings.database_path}
            )
            self._load_settings(defaults, draft=True)

    @Slot()
    def _open_path(self, path: Path) -> None:
        target = path if path.is_dir() else path.parent
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(target))):
            _set_status(self.settings_status_label, f"无法打开文件夹：{target}", "error")


def _set_status(label: QLabel, text: str, state: str = "") -> None:
    label.setText(text)
    if label.property("state") != state:
        label.setProperty("state", state)
        label.style().unpolish(label)
        label.style().polish(label)


def _numeric_text(value: float) -> str:
    return repr(value).removesuffix(".0")


def _input(name: str, caption: str) -> QLineEdit:
    field = QLineEdit()
    field.setObjectName(name)
    field.setAccessibleName(caption)
    return field


def _label(text: str, style: str = "pageDescription") -> QLabel:
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setObjectName(style)
    label.setText(text)
    return label


def _column() -> tuple[QWidget, QVBoxLayout]:
    group = QWidget()
    layout = QVBoxLayout(group)
    layout.setContentsMargins(0, 2, 0, 2)
    layout.setSpacing(12)
    return group, layout
