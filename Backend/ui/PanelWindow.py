import ctypes
import os
import sys

import keyboard
import qtawesome as qta
from PyQt6.QtCore import Qt, QTimer, QSize, pyqtSignal, QObject
from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QFrame, QStackedWidget
)
from PyQt6.QtWidgets import QGridLayout
from ai.EXPManager import exp_manager
from ai.MoodController import mood
import ui.utils.Theme as Theme
from ui.pages.ChatHistoryPage import ChatHistoryPage
from ui.pages.PreferencesPage import PreferencesPage
from ui.pages.SettingsPage import SettingsPage
from ui.pages.ToolsPage import ToolsPage
from ui.componenets.NavButton import NavButton
from ui.componenets.ProfileSection import ProfileSection
from ui.utils.Constants import (
    ASSETS_DIR,
    MOOD_IMAGE_MAP,
    MOOD_REFRESH_INTERVAL_MS,
    TAB_HISTORY,
    TAB_SETTINGS,
    TAB_PREFERENCES,
    TAB_TOOLS,
    load_oxanium_family,
)
from ui.utils.Typography import FONT_WEIGHT_BOLD
from ui.utils.Shapes import (
    RADIUS_MD,
    RADIUS_XL,
    BORDER_THIN,
    ICON_SIZE_MD,
    ICON_SIZE_LG,
    BUTTON_HEIGHT_MD,
    SCROLLBAR_WIDTH,
    SCROLLBAR_HANDLE_RADIUS,
    SCROLLBAR_HANDLE_MIN_HEIGHT, BUTTON_HEIGHT_SM, RADIUS_SM,
)
from ui.utils.Spacing import (
    SPACE_0,
    SPACE_XS,
    LAYOUT_SPACING_LOOSE,
    SIDEBAR_WIDTH,
    SIDEBAR_PADDING,
    MAIN_AREA_PADDING,
)


class _AvatarSignals(QObject):
    mood_changed = pyqtSignal(str)


# Cross-thread bridge for set_avatar_mood(): Orchestrator's worker
# thread can't touch PanelWindow's QLabel/QPixmap directly, so
# Server.py emits this instead of calling the method — same pattern
# as Theme.theme_signals.
avatar_signals = _AvatarSignals()


class DraggableFrame(QFrame):
    def __init__(self):
        super().__init__()
        self._drag_offset = None
        self._corner_widget = None

    def set_corner_widget(self, widget):
        """Pin a widget to the top-right corner, ignoring layout margins."""
        self._corner_widget = widget
        widget.setParent(self)
        self._place_corner_widget()
        widget.show()

    def _place_corner_widget(self):
        if self._corner_widget is None:
            return
        self._corner_widget.move(self.width() - self._corner_widget.width(), 0)
        self._corner_widget.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_corner_widget()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = (
                event.globalPosition().toPoint() - self.window().frameGeometry().topLeft()
            )
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.window().move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)


class PanelWindow(QWidget):

    toggle_requested = pyqtSignal()

    def __init__(self, process_question):
        super().__init__()

        self.process_question = process_question
        self.font_family = load_oxanium_family()
        self.nav_buttons = []

        self.setWindowTitle("Venus Panel")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.resize(950, 620)

        self.toggle_requested.connect(self.toggle)
        avatar_signals.mood_changed.connect(self.set_avatar_mood)

        panel_signals.toggle_requested.connect(self.toggle)

        root = QHBoxLayout(self)
        root.setContentsMargins(SPACE_0, SPACE_0, SPACE_0, SPACE_0)
        root.setSpacing(SPACE_XS)

        self._sidebar_frame = self._build_sidebar()
        root.addWidget(self._sidebar_frame)
        root.addWidget(self._build_main_area(), stretch=1)

        Theme.theme_signals.changed.connect(self._on_theme_changed)
        self._on_theme_changed()

        self._mood_timer = QTimer(self)
        self._mood_timer.timeout.connect(self._refresh_mood)
        self._mood_timer.start(MOOD_REFRESH_INTERVAL_MS)

    def _on_theme_changed(self):
        self._apply_window_style()
        self._apply_sidebar_style()
        self._apply_divider_style()
        self._apply_heart_icon()
        self._apply_close_button_style()

    def _apply_window_style(self):
        scrollbar_top_margin = BUTTON_HEIGHT_SM + SPACE_XS + 12
        scrollbar_bottom_margin = 24

        self.setStyleSheet(f"""
            QWidget {{
                background-color: {Theme.BG_DARK};
                color: white;
                font-family: "{self.font_family}";
            }}
            QScrollBar:vertical {{
                background: #2a0a33;
                width: {SCROLLBAR_WIDTH}px;
                margin: {scrollbar_top_margin}px {SPACE_XS}px {scrollbar_bottom_margin}px {SPACE_XS}px;
            }}
            QScrollBar::handle:vertical {{
                background: {Theme.ACCENT};
                border-radius: {SCROLLBAR_HANDLE_RADIUS}px;
                min-height: {SCROLLBAR_HANDLE_MIN_HEIGHT}px;
            }}
            QScrollBar::add-page:vertical,
            QScrollBar::sub-page:vertical {{
                background: #2a0a33;
            }}
            QScrollBar::add-line:vertical,
            QScrollBar::sub-line:vertical {{
                height: 0px;
            }}
        """)

    def _apply_sidebar_style(self):
        self._sidebar_frame.setStyleSheet(f"""
            QFrame {{
                background-color: {Theme.BG_SURFACE};
                border: none;
                border-radius: {RADIUS_XL}px;
            }}
        """)

    def _apply_divider_style(self):
        self._divider.setStyleSheet(f"background-color: {Theme.ACCENT}; border: none;")

    def _apply_heart_icon(self):
        self._sidebar_heart.setPixmap(qta.icon("fa5s.heart", color=Theme.ACCENT).pixmap(QSize(ICON_SIZE_LG, ICON_SIZE_LG)))

    def _apply_close_button_style(self):
        self._close_button.setIcon(qta.icon("fa5s.times", color="white", color_active="white"))
        self._close_button.setStyleSheet(f"""
            QPushButton {{
                background-color: {Theme.ACCENT};
                border: none;
                border-radius: 0px;
                padding: 0px;
                margin: 0px;
            }}
            QPushButton:hover {{
                background-color: {Theme.ACCENT_SOFT};
            }}
        """)

    def _build_sidebar(self):
        sidebar = DraggableFrame()
        sidebar.setFixedWidth(SIDEBAR_WIDTH)

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(*SIDEBAR_PADDING)
        layout.setSpacing(LAYOUT_SPACING_LOOSE)

        history_button = NavButton("fa5s.comment", "Chat", active=True)
        settings_button = NavButton("fa5s.cog", "Settings")
        preferences_button = NavButton("fa5s.sliders-h", "Preferences")
        tools_button = NavButton("fa5s.wrench", "Tools")

        history_button.clicked.connect(lambda: self._switch_tab(TAB_HISTORY))
        settings_button.clicked.connect(lambda: self._switch_tab(TAB_SETTINGS))
        preferences_button.clicked.connect(lambda: self._switch_tab(TAB_PREFERENCES))
        tools_button.clicked.connect(lambda: self._switch_tab(TAB_TOOLS))

        self.nav_buttons = [history_button, settings_button, preferences_button, tools_button]

        for button in self.nav_buttons:
            layout.addWidget(button)

        self._divider = QFrame()
        self._divider.setFixedHeight(BORDER_THIN)
        layout.addSpacing(SPACE_XS)
        layout.addWidget(self._divider)

        self._sidebar_heart = QLabel()
        self._sidebar_heart.setStyleSheet("border: none; background: transparent;")

        self.profile_section = ProfileSection(ASSETS_DIR)
        layout.addWidget(self.profile_section)
        layout.addStretch()
        layout.addWidget(self._sidebar_heart, alignment=Qt.AlignmentFlag.AlignLeft)

        return sidebar

    def _switch_tab(self, index):
        self.content_stack.setCurrentIndex(index)
        for button_index, button in enumerate(self.nav_buttons):
            button.set_active(button_index == index)

    def set_avatar_mood(self, mood_state):
        """Swap the sidebar avatar image based on a mood state string.

        mood_state: one of "ANGER", "BORED", "TIRED", "POUTY", "NORMAL"
        (case-insensitive). Falls back to the normal image on an
        unrecognized value.
        """
        filename = MOOD_IMAGE_MAP.get(mood_state.upper(), "venus_profile.png")
        image_path = os.path.join(ASSETS_DIR, filename)
        self.profile_section.set_avatar_image(image_path)

    def _refresh_mood(self):
        if not self.isVisible():
            return

        self.profile_section.update_mood(mood.anger, mood.energy, mood.boredom, mood.affection)
        self._refresh_exp()

    def _refresh_exp(self):
        current_xp, xp_needed = exp_manager.progress()
        self.profile_section.update_exp(exp_manager.level, current_xp, xp_needed)

    def _build_main_area(self):
        container = DraggableFrame()
        container.setObjectName("mainArea")
        container.setStyleSheet("""
            #mainArea {
                background-color: #080108;
            }
        """)

        layout = QGridLayout(container)
        layout.setContentsMargins(*MAIN_AREA_PADDING)
        layout.setSpacing(0)

        self.content_stack = QStackedWidget()
        self.content_stack.addWidget(ChatHistoryPage(self.process_question))
        self.content_stack.addWidget(SettingsPage())
        self.content_stack.addWidget(PreferencesPage())
        self.content_stack.addWidget(ToolsPage())
        layout.addWidget(self.content_stack, 0, 0)

        self._build_close_button()
        container.set_corner_widget(self._close_button)

        return container

    def _build_close_button(self):
        self._close_button = QPushButton()
        self._close_button.setIconSize(QSize(ICON_SIZE_MD, ICON_SIZE_MD))
        self._close_button.setFixedSize(56, BUTTON_HEIGHT_SM)
        self._close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close_button.clicked.connect(self.hide)

    def _build_header(self):
        header = QHBoxLayout()
        header.addStretch()

        self._close_button = QPushButton()
        self._close_button.setIconSize(QSize(ICON_SIZE_MD, ICON_SIZE_MD))
        self._close_button.setFixedSize(BUTTON_HEIGHT_SM, BUTTON_HEIGHT_SM)
        self._close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close_button.clicked.connect(self.hide)
        header.addWidget(self._close_button)

        return header

    def _force_foreground(self):
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        hwnd = int(self.winId())
        foreground_hwnd = user32.GetForegroundWindow()
        foreground_thread = user32.GetWindowThreadProcessId(foreground_hwnd, None)
        this_thread = kernel32.GetCurrentThreadId()

        attached = False
        if foreground_thread and foreground_thread != this_thread:
            attached = bool(user32.AttachThreadInput(foreground_thread, this_thread, True))

        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(foreground_thread, this_thread, False)

    def toggle(self):
        if self.isVisible():
            self.hide()
            return

        self.setWindowState(
            (self.windowState() & ~Qt.WindowState.WindowMinimized) | Qt.WindowState.WindowActive
        )
        self.show()
        self.raise_()
        self.activateWindow()
        self._force_foreground()
        self._refresh_mood()


def start_panel_window(process_question, hotkey="ctrl+alt+h"):
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet("QPushButton { outline: none; }")

    window = PanelWindow(process_question)
    keyboard.add_hotkey(hotkey, window.toggle_requested.emit)
    print(f"[PanelWindow] Hotkey '{hotkey}' registered globally.")

    sys.exit(app.exec())

class _PanelSignals(QObject):
    toggle_requested = pyqtSignal()


panel_signals = _PanelSignals()