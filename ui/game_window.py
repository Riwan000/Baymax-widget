"""Native PySide6 Desktop Game Companion Window for Baymax.

100% native Qt widgets: zero web browser, zero HTML, zero HTTP server.
Features:
- RPG HUD: Level, XP bar, Baymax HP, Baymax Battery/Energy, Streaks
- Companion Quests: Daily quests with live progress bars and XP rewards
- Action Deck: One-click interactive buttons (Drink Water, Take Break, Pet Baymax)
- Active AI Missions: Real-time Claude & Antigravity sessions with 1-click Approve/Deny
- Brain Inspector: Developer DNA, learned facts manager, workspaces
- Health Center: Ergonomics, sleep rhythms, and vitals
- Single-instance IPC via QLocalServer
- Geometry persistence across reboots
"""

from datetime import datetime
import json
from pathlib import Path
import sys
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import status_store
import permission_delivery
from ui.permission_relay import deliver_in_background
from companion.brain import memory
from companion.dashboard.icon import ensure_icon
from companion.game.engine import get_game_engine
from companion.health.sensor import health_manager

WINDOW_STATE_FILE = Path(__file__).resolve().parent.parent / "companion" / "data" / "game_window_state.json"
SINGLE_INSTANCE_SERVER_NAME = "baymax-game-companion-ipc"

GAME_QSS = """
QWidget {
    background-color: #0b1120;
    color: #e2e8f0;
    font-family: "Segoe UI", -apple-system, sans-serif;
    font-size: 13px;
}

QTabWidget::pane {
    border: 1px solid #1e293b;
    background-color: #0f172a;
    border-radius: 8px;
    padding: 8px;
}

QTabBar::tab {
    background-color: #1e293b;
    color: #94a3b8;
    padding: 10px 20px;
    margin-right: 4px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    font-weight: 600;
}

QTabBar::tab:selected {
    background-color: #0f172a;
    color: #38bdf8;
    border-bottom: 2px solid #38bdf8;
}

QTabBar::tab:hover:!selected {
    background-color: #334155;
    color: #f1f5f9;
}

QProgressBar {
    background-color: #1e293b;
    border: 1px solid #334155;
    border-radius: 6px;
    text-align: center;
    font-weight: 700;
    color: #ffffff;
    height: 18px;
}

QProgressBar::chunk {
    border-radius: 5px;
}

QScrollArea {
    border: none;
    background-color: transparent;
}

QScrollBar:vertical {
    border: none;
    background: #0f172a;
    width: 8px;
    margin: 0px;
}

QScrollBar::handle:vertical {
    background: #334155;
    min-height: 20px;
    border-radius: 4px;
}

QScrollBar::handle:vertical:hover {
    background: #475569;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}

QPushButton {
    background-color: #1e293b;
    color: #f8fafc;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 8px 14px;
    font-weight: 600;
}

QPushButton:hover {
    background-color: #334155;
    border-color: #475569;
}

QPushButton:pressed {
    background-color: #0284c7;
    border-color: #38bdf8;
}

QPushButton.primary {
    background-color: #059669;
    border: 1px solid #10b981;
}

QPushButton.primary:hover {
    background-color: #10b981;
}

QPushButton.danger {
    background-color: #dc2626;
    border: 1px solid #ef4444;
}

QPushButton.danger:hover {
    background-color: #ef4444;
}
"""


class GameWindow(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Baymax Game Companion 🎮")
        self.setMinimumSize(940, 680)
        self.setStyleSheet(GAME_QSS)

        # Set window icon
        icon_path = ensure_icon()
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))

        self.game = get_game_engine()

        self._build_ui()
        self._load_geometry()

        # Update timer: 1 second interval for live HUD and session refresh
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_all)
        self.timer.start(1000)

        # Initial refresh
        self.refresh_all()

    def _build_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(14)

        # --- Top HUD Header ---
        hud_frame = QFrame()
        hud_frame.setStyleSheet(
            "QFrame { background-color: #0f172a; border: 1px solid #1e293b; border-radius: 10px; padding: 12px; }"
        )
        hud_layout = QHBoxLayout(hud_frame)
        hud_layout.setContentsMargins(8, 8, 8, 8)
        hud_layout.setSpacing(20)

        # Avatar & Baymax status
        avatar_box = QVBoxLayout()
        avatar_box.setSpacing(2)
        self.avatar_title = QLabel("🤖 BAYMAX")
        self.avatar_title.setStyleSheet("font-size: 16px; font-weight: 800; color: #10b981; letter-spacing: 1px;")
        self.avatar_status = QLabel("ONLINE 🟢")
        self.avatar_status.setStyleSheet("font-size: 11px; font-weight: 700; color: #38bdf8;")
        avatar_box.addWidget(self.avatar_title)
        avatar_box.addWidget(self.avatar_status)
        hud_layout.addLayout(avatar_box)

        # Baymax HP Bar
        hp_box = QVBoxLayout()
        hp_box.setSpacing(4)
        hp_header = QHBoxLayout()
        hp_label = QLabel("❤️ Baymax Vitality (HP)")
        hp_label.setStyleSheet("font-size: 12px; font-weight: 700; color: #f87171;")
        self.hp_value_label = QLabel("100 / 100")
        self.hp_value_label.setStyleSheet("font-size: 12px; font-weight: 700; color: #f87171;")
        hp_header.addWidget(hp_label)
        hp_header.addStretch()
        hp_header.addWidget(self.hp_value_label)
        self.hp_bar = QProgressBar()
        self.hp_bar.setRange(0, 100)
        self.hp_bar.setValue(100)
        self.hp_bar.setStyleSheet(
            "QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #ef4444, stop:1 #10b981); }"
        )
        hp_box.addLayout(hp_header)
        hp_box.addWidget(self.hp_bar)
        hud_layout.addLayout(hp_box, 1)

        # Baymax Energy Bar
        energy_box = QVBoxLayout()
        energy_box.setSpacing(4)
        energy_header = QHBoxLayout()
        energy_label = QLabel("⚡ Battery & Energy")
        energy_label.setStyleSheet("font-size: 12px; font-weight: 700; color: #38bdf8;")
        self.energy_value_label = QLabel("100 / 100")
        self.energy_value_label.setStyleSheet("font-size: 12px; font-weight: 700; color: #38bdf8;")
        energy_header.addWidget(energy_label)
        energy_header.addStretch()
        energy_header.addWidget(self.energy_value_label)
        self.energy_bar = QProgressBar()
        self.energy_bar.setRange(0, 100)
        self.energy_bar.setValue(100)
        self.energy_bar.setStyleSheet(
            "QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0284c7, stop:1 #38bdf8); }"
        )
        energy_box.addLayout(energy_header)
        energy_box.addWidget(self.energy_bar)
        hud_layout.addLayout(energy_box, 1)

        # Player Level & XP Bar
        xp_box = QVBoxLayout()
        xp_box.setSpacing(4)
        xp_header = QHBoxLayout()
        self.level_badge = QLabel("LVL 1: Junior Intern 🐣")
        self.level_badge.setStyleSheet("font-size: 12px; font-weight: 800; color: #facc15;")
        self.xp_value_label = QLabel("0 / 100 XP")
        self.xp_value_label.setStyleSheet("font-size: 12px; font-weight: 700; color: #facc15;")
        xp_header.addWidget(self.level_badge)
        xp_header.addStretch()
        xp_header.addWidget(self.xp_value_label)
        self.xp_bar = QProgressBar()
        self.xp_bar.setRange(0, 100)
        self.xp_bar.setValue(0)
        self.xp_bar.setStyleSheet(
            "QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #d97706, stop:1 #facc15); }"
        )
        xp_box.addLayout(xp_header)
        xp_box.addWidget(self.xp_bar)
        hud_layout.addLayout(xp_box, 1)

        # Daily Streak Badge
        self.streak_badge = QLabel("🔥 1 Day Streak")
        self.streak_badge.setStyleSheet(
            "background-color: #1e293b; border: 1px solid #475569; border-radius: 8px; "
            "padding: 8px 12px; font-size: 13px; font-weight: 800; color: #fb923c;"
        )
        self.streak_badge.setAlignment(Qt.AlignCenter)
        hud_layout.addWidget(self.streak_badge)

        # OpenRouter Credits Pill
        self.hud_openrouter_badge = QPushButton("🪙 OpenRouter: ...")
        self.hud_openrouter_badge.setStyleSheet(
            "QPushButton { background-color: #1e293b; border: 1px solid #059669; border-radius: 8px; "
            "padding: 8px 12px; font-size: 13px; font-weight: 800; color: #10b981; } "
            "QPushButton:hover { background-color: #064e3b; border-color: #10b981; color: #6ee7b7; }"
        )
        self.hud_openrouter_badge.setCursor(Qt.PointingHandCursor)
        self.hud_openrouter_badge.setToolTip("OpenRouter Account Balance (Click to refresh)")
        self.hud_openrouter_badge.clicked.connect(self._refresh_openrouter_credits)
        hud_layout.addWidget(self.hud_openrouter_badge)

        main_layout.addWidget(hud_frame)

        # --- Tabs ---
        self.tabs = QTabWidget()
        self.tab_game = self._build_game_tab()
        self.tab_missions = self._build_missions_tab()
        self.tab_brain = self._build_brain_tab()
        self.tab_health = self._build_health_tab()

        self.tabs.addTab(self.tab_game, "🎮 Companion Quests")
        self.tabs.addTab(self.tab_missions, "⚡ Live AI Missions")
        self.tabs.addTab(self.tab_brain, "🧠 Developer Brain")
        self.tabs.addTab(self.tab_health, "📊 Health & Circadian")

        main_layout.addWidget(self.tabs, 1)

    # =========================================================================
    # TAB 1: 🎮 Companion Quests & Actions
    # =========================================================================
    def _build_game_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setSpacing(14)
        layout.setContentsMargins(10, 10, 10, 10)

        # Action Deck (Interactive Buttons)
        action_box = QFrame()
        action_box.setStyleSheet("background-color: #1e293b; border-radius: 8px; padding: 10px;")
        act_layout = QHBoxLayout(action_box)
        act_layout.setSpacing(12)

        deck_title = QLabel("⚡ QUICK ACTIONS:")
        deck_title.setStyleSheet("font-weight: 800; color: #94a3b8; font-size: 11px;")
        act_layout.addWidget(deck_title)

        btn_water = QPushButton("💧 Drink Water (+20 XP)")
        btn_water.setProperty("class", "primary")
        btn_water.clicked.connect(self._action_drink_water)
        act_layout.addWidget(btn_water)

        btn_break = QPushButton("🧘 5m Posture Break (+25 XP)")
        btn_break.clicked.connect(self._action_take_break)
        act_layout.addWidget(btn_break)

        btn_pet = QPushButton("❤️ Pet Baymax (+10 Energy)")
        btn_pet.clicked.connect(self._action_pet_baymax)
        act_layout.addWidget(btn_pet)

        act_layout.addStretch()

        btn_save = QPushButton("💾 Save Game")
        btn_save.clicked.connect(self._action_save_game)
        act_layout.addWidget(btn_save)

        layout.addWidget(action_box)

        # Splitter: Quests on Left, Feed/Trophies on Right
        splitter = QSplitter(Qt.Horizontal)

        # Left Column: Daily Quests
        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)
        q_label = QLabel("📋 DAILY QUESTS (Resets at Midnight)")
        q_label.setStyleSheet("font-size: 13px; font-weight: 800; color: #38bdf8; margin-bottom: 6px;")
        left_layout.addWidget(q_label)

        self.quests_scroll = QScrollArea()
        self.quests_scroll.setWidgetResizable(True)
        self.quests_container = QWidget()
        self.quests_layout = QVBoxLayout(self.quests_container)
        self.quests_layout.setSpacing(8)
        self.quests_layout.setContentsMargins(0, 0, 0, 0)
        self.quests_scroll.setWidget(self.quests_container)
        left_layout.addWidget(self.quests_scroll, 1)

        splitter.addWidget(left_widget)

        # Right Column: Live Event Log & Achievements
        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(8)

        log_label = QLabel("📜 LIVE COMPANION LOG")
        log_label.setStyleSheet("font-size: 13px; font-weight: 800; color: #10b981;")
        right_layout.addWidget(log_label)

        self.log_scroll = QScrollArea()
        self.log_scroll.setWidgetResizable(True)
        self.log_container = QWidget()
        self.log_layout = QVBoxLayout(self.log_container)
        self.log_layout.setSpacing(4)
        self.log_layout.setContentsMargins(0, 0, 0, 0)
        self.log_scroll.setWidget(self.log_container)
        right_layout.addWidget(self.log_scroll, 1)

        # Achievements Showcase Preview
        ach_label = QLabel("🏆 TROPHY ROOM")
        ach_label.setStyleSheet("font-size: 13px; font-weight: 800; color: #facc15; margin-top: 6px;")
        right_layout.addWidget(ach_label)

        self.ach_container = QWidget()
        self.ach_layout = QHBoxLayout(self.ach_container)
        self.ach_layout.setSpacing(8)
        self.ach_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self.ach_container)

        splitter.addWidget(right_widget)
        splitter.setSizes([480, 420])
        layout.addWidget(splitter, 1)

        return widget

    # =========================================================================
    # TAB 2: ⚡ Live AI Missions (Antigravity & Claude Code)
    # =========================================================================
    def _build_missions_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        header = QHBoxLayout()
        m_title = QLabel("⚡ ACTIVE AI MISSIONS & SESSIONS")
        m_title.setStyleSheet("font-size: 13px; font-weight: 800; color: #38bdf8;")
        header.addWidget(m_title)
        header.addStretch()

        self.session_count_label = QLabel("0 Active")
        self.session_count_label.setStyleSheet("font-size: 12px; font-weight: 700; color: #94a3b8;")
        header.addWidget(self.session_count_label)
        layout.addLayout(header)

        # OpenRouter Cloud Credits Card
        or_card = QFrame()
        or_card.setStyleSheet("background-color: #1e293b; border: 1px solid #334155; border-radius: 8px; padding: 12px;")
        or_card_layout = QVBoxLayout(or_card)
        or_card_layout.setSpacing(8)

        or_hdr = QHBoxLayout()
        or_title = QLabel("🪙 OPENROUTER CLOUD CREDITS & USAGE")
        or_title.setStyleSheet("font-size: 12px; font-weight: 800; color: #10b981;")
        or_hdr.addWidget(or_title)
        or_hdr.addStretch()

        btn_refresh_or = QPushButton("↻ Refresh")
        btn_refresh_or.setStyleSheet("padding: 4px 10px; font-size: 11px;")
        btn_refresh_or.clicked.connect(self._refresh_openrouter_credits)
        or_hdr.addWidget(btn_refresh_or)

        def _open_or_site():
            import os
            try:
                os.startfile("https://openrouter.ai/credits")
            except Exception:
                pass

        btn_portal_or = QPushButton("🌐 OpenRouter.ai")
        btn_portal_or.setStyleSheet("padding: 4px 10px; font-size: 11px;")
        btn_portal_or.clicked.connect(_open_or_site)
        or_hdr.addWidget(btn_portal_or)
        or_card_layout.addLayout(or_hdr)

        stats_row = QHBoxLayout()
        stats_row.setSpacing(10)

        def make_stat_box(title, initial_val, color_hex):
            box = QFrame()
            box.setStyleSheet("background-color: #0f172a; border-radius: 6px; padding: 8px;")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(6, 4, 6, 4)
            bl.setSpacing(2)
            t = QLabel(title)
            t.setStyleSheet("font-size: 10px; font-weight: 700; color: #94a3b8;")
            v = QLabel(initial_val)
            v.setStyleSheet(f"font-size: 18px; font-weight: 800; color: {color_hex};")
            bl.addWidget(t)
            bl.addWidget(v)
            return box, v

        box_rem, self.val_or_rem = make_stat_box("REMAINING CREDITS", "...", "#10b981")
        box_used, self.val_or_used = make_stat_box("TOTAL CONSUMED", "...", "#facc15")
        box_tot, self.val_or_tot = make_stat_box("TOTAL DEPOSITED", "...", "#38bdf8")

        stats_row.addWidget(box_rem, 1)
        stats_row.addWidget(box_used, 1)
        stats_row.addWidget(box_tot, 1)
        or_card_layout.addLayout(stats_row)

        layout.addWidget(or_card)

        self.missions_scroll = QScrollArea()
        self.missions_scroll.setWidgetResizable(True)
        self.missions_container = QWidget()
        self.missions_layout = QVBoxLayout(self.missions_container)
        self.missions_layout.setSpacing(10)
        self.missions_layout.setContentsMargins(0, 0, 0, 0)
        self.missions_scroll.setWidget(self.missions_container)
        layout.addWidget(self.missions_scroll, 1)

        return widget

    # =========================================================================
    # TAB 3: 🧠 Developer Brain & Memory
    # =========================================================================
    def _build_brain_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(12)

        # Developer DNA Tags
        dna_title = QLabel("🧬 DEVELOPER DNA PROFILE")
        dna_title.setStyleSheet("font-size: 13px; font-weight: 800; color: #38bdf8;")
        layout.addWidget(dna_title)

        self.dna_frame = QFrame()
        self.dna_frame.setStyleSheet("background-color: #1e293b; border-radius: 8px; padding: 10px;")
        self.dna_layout = QVBoxLayout(self.dna_frame)
        layout.addWidget(self.dna_frame)

        # Learned Facts Manager
        facts_header = QHBoxLayout()
        facts_title = QLabel("💡 LEARNED DEVELOPER FACTS")
        facts_title.setStyleSheet("font-size: 13px; font-weight: 800; color: #10b981;")
        facts_header.addWidget(facts_title)
        facts_header.addStretch()

        btn_add_fact = QPushButton("+ Add Fact")
        btn_add_fact.setProperty("class", "primary")
        btn_add_fact.clicked.connect(self._dialog_add_fact)
        facts_header.addWidget(btn_add_fact)
        layout.addLayout(facts_header)

        self.facts_table = QTableWidget()
        self.facts_table.setColumnCount(4)
        self.facts_table.setHorizontalHeaderLabels(["ID", "Category", "Fact", "Action"])
        self.facts_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.facts_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.facts_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.facts_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.facts_table.setStyleSheet(
            "QTableWidget { background-color: #0f172a; gridline-color: #1e293b; border-radius: 6px; } "
            "QHeaderView::section { background-color: #1e293b; font-weight: 700; color: #94a3b8; border: none; padding: 6px; }"
        )
        layout.addWidget(self.facts_table, 1)

        return widget

    # =========================================================================
    # TAB 4: 📊 Health & Circadian Rhythms
    # =========================================================================
    def _build_health_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(14)

        v_title = QLabel("🏥 MEDICAL BAY & ERGONOMICS")
        v_title.setStyleSheet("font-size: 14px; font-weight: 800; color: #10b981;")
        layout.addWidget(v_title)

        grid = QGridLayout()
        grid.setSpacing(12)

        def make_card(title_str, initial_val, color_hex):
            frame = QFrame()
            frame.setStyleSheet(
                f"background-color: #1e293b; border: 1px solid #334155; border-radius: 8px; padding: 12px;"
            )
            fl = QVBoxLayout(frame)
            t = QLabel(title_str)
            t.setStyleSheet("font-size: 11px; font-weight: 700; color: #94a3b8;")
            v = QLabel(initial_val)
            v.setStyleSheet(f"font-size: 22px; font-weight: 800; color: {color_hex};")
            fl.addWidget(t)
            fl.addWidget(v)
            return frame, v

        self.card_focus_streak, self.val_focus_streak = make_card("FOCUS STREAK", "0 min", "#38bdf8")
        self.card_focus_total, self.val_focus_total = make_card("TOTAL FOCUS TODAY", "0 min", "#10b981")
        self.card_breaks, self.val_breaks = make_card("BREAKS TAKEN", "0", "#facc15")
        self.card_water, self.val_water = make_card("WATER HYDRATION", "0 glasses", "#60a5fa")

        grid.addWidget(self.card_focus_streak, 0, 0)
        grid.addWidget(self.card_focus_total, 0, 1)
        grid.addWidget(self.card_breaks, 1, 0)
        grid.addWidget(self.card_water, 1, 1)
        layout.addLayout(grid)

        # Sleep & Circadian rhythm details
        c_title = QLabel("🌙 CIRCADIAN SLEEP RHYTHM")
        c_title.setStyleSheet("font-size: 13px; font-weight: 800; color: #818cf8; margin-top: 10px;")
        layout.addWidget(c_title)

        self.sleep_card = QFrame()
        self.sleep_card.setStyleSheet(
            "background-color: #1e293b; border: 1px solid #334155; border-radius: 8px; padding: 12px;"
        )
        s_layout = QVBoxLayout(self.sleep_card)
        self.sleep_info_label = QLabel("Analyzing circadian sleep schedule...")
        self.sleep_info_label.setStyleSheet("font-size: 13px; color: #e2e8f0; line-height: 1.4;")
        s_layout.addWidget(self.sleep_info_label)
        layout.addWidget(self.sleep_card)

        layout.addStretch()
        return widget

    # =========================================================================
    # ACTIONS & BUTTON HANDLERS
    # =========================================================================
    def _action_drink_water(self):
        health_manager.ergonomics.log_water(1)
        self.refresh_all()

    def _action_take_break(self):
        self.game.advance_quest("quest_breaks", 1)
        self.game.adjust_energy(15, "5m Break")
        self.game.adjust_hp(15, "Posture stretch")
        self.game.add_xp(25, "Took healthy 5m break 🧘")
        self.refresh_all()

    def _action_pet_baymax(self):
        self.game.adjust_energy(10, "Affection received")
        self.game.adjust_hp(5, "Fist bump")
        self.game.log_event("fist_bump", "👊 Balalala~ Baymax is satisfied with your care. (+10 Energy)")
        self.refresh_all()

    def _action_save_game(self):
        self.game.save()
        QMessageBox.information(
            self,
            "Save State",
            f"Game state successfully saved!\nLevel: {self.game.level}\nTotal XP: {self.game.total_xp}\nStreak: {self.game.streak_days} days\n\nYour progress is safe across reboots.",
        )

    def _dialog_add_fact(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Add Learned Fact")
        dialog.setFixedWidth(400)
        dl = QVBoxLayout(dialog)

        dl.addWidget(QLabel("Category (e.g. habit, tool, preference, project):"))
        cat_in = QLineEdit()
        cat_in.setPlaceholderText("preference")
        dl.addWidget(cat_in)

        dl.addWidget(QLabel("Fact:"))
        fact_in = QLineEdit()
        fact_in.setPlaceholderText("Prefers dark mode and concise comments")
        dl.addWidget(fact_in)

        buttons = QHBoxLayout()
        btn_submit = QPushButton("Save")
        btn_submit.setProperty("class", "primary")
        btn_submit.clicked.connect(dialog.accept)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(dialog.reject)
        buttons.addWidget(btn_cancel)
        buttons.addWidget(btn_submit)
        dl.addLayout(buttons)

        if dialog.exec():
            c = cat_in.text().strip().lower() or "preference"
            f = fact_in.text().strip()
            if f:
                memory.add_user_fact(c, f, source="game_ui")
                self.game.add_xp(15, "Added memory fact 🧠")
                self.refresh_all()

    # =========================================================================
    # REFRESH LOOPS
    # =========================================================================
    def refresh_all(self):
        self._refresh_hud()
        self._refresh_quests()
        self._refresh_logs()
        self._refresh_achievements()
        self._refresh_missions()
        self._refresh_brain()
        self._refresh_health()
        self._refresh_openrouter()

    def _refresh_openrouter_credits(self):
        try:
            import openrouter_credits
            self.hud_openrouter_badge.setText("🪙 OpenRouter: ↻ ...")
            openrouter_credits.get_credits(force=True)
            QTimer.singleShot(1000, self._refresh_openrouter)
        except Exception:
            pass

    def _refresh_openrouter(self):
        try:
            import openrouter_credits
            data = openrouter_credits.get_credits()
            status = data.get("status")
            formatted = data.get("formatted", "...")
            rem = data.get("remaining")
            used = data.get("total_usage")
            total = data.get("total_credits")
            tier = data.get("tier", "normal")

            if status == "ok" and rem is not None:
                self.hud_openrouter_badge.setText(f"🪙 OpenRouter: {formatted}")
                if tier == "warn":
                    self.hud_openrouter_badge.setStyleSheet(
                        "QPushButton { background-color: #1e293b; border: 1px solid #facc15; border-radius: 8px; "
                        "padding: 8px 12px; font-size: 13px; font-weight: 800; color: #facc15; } "
                        "QPushButton:hover { background-color: #713f12; border-color: #fde047; color: #fef08a; }"
                    )
                elif tier == "critical":
                    self.hud_openrouter_badge.setStyleSheet(
                        "QPushButton { background-color: #1e293b; border: 1px solid #ef4444; border-radius: 8px; "
                        "padding: 8px 12px; font-size: 13px; font-weight: 800; color: #ef4444; } "
                        "QPushButton:hover { background-color: #7f1d1d; border-color: #f87171; color: #fca5a5; }"
                    )
                else:
                    self.hud_openrouter_badge.setStyleSheet(
                        "QPushButton { background-color: #1e293b; border: 1px solid #059669; border-radius: 8px; "
                        "padding: 8px 12px; font-size: 13px; font-weight: 800; color: #10b981; } "
                        "QPushButton:hover { background-color: #064e3b; border-color: #10b981; color: #6ee7b7; }"
                    )
                if hasattr(self, "val_or_rem"):
                    self.val_or_rem.setText(openrouter_credits.format_currency(rem))
                    self.val_or_used.setText(openrouter_credits.format_currency(used))
                    self.val_or_tot.setText(openrouter_credits.format_currency(total))
            elif status == "no_key":
                self.hud_openrouter_badge.setText("🪙 OpenRouter: No Key")
                if hasattr(self, "val_or_rem"):
                    self.val_or_rem.setText("No Key")
                    self.val_or_used.setText("—")
                    self.val_or_tot.setText("—")
            elif status == "error":
                self.hud_openrouter_badge.setText("🪙 OpenRouter: Err")
                if hasattr(self, "val_or_rem"):
                    self.val_or_rem.setText("Error")
        except Exception:
            pass

    def _refresh_hud(self):
        state = self.game.get_state()
        self.level_badge.setText(f"LVL {state['level']}: {state['title']}")
        needed = state["xp_needed"]
        curr = state["current_xp"]
        self.xp_value_label.setText(f"{curr} / {needed} XP")
        self.xp_bar.setValue(int(state["xp_progress_ratio"] * 100))

        hp = state["baymax_hp"]
        self.hp_value_label.setText(f"{hp} / 100 HP")
        self.hp_bar.setValue(hp)

        energy = state["baymax_energy"]
        self.energy_value_label.setText(f"{energy} / 100 Energy")
        self.energy_bar.setValue(energy)

        self.streak_badge.setText(f"🔥 {state['streak_days']} Day Streak")

    def _refresh_quests(self):
        # Clear existing
        while self.quests_layout.count():
            item = self.quests_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        quests = self.game.get_daily_quests()
        for q in quests:
            card = QFrame()
            card.setStyleSheet(
                "QFrame { background-color: #1e293b; border: 1px solid #334155; border-radius: 8px; padding: 10px; }"
            )
            cl = QVBoxLayout(card)
            cl.setSpacing(4)

            header = QHBoxLayout()
            t = QLabel(q["title"])
            t.setStyleSheet("font-weight: 700; font-size: 13px; color: #f8fafc;")
            header.addWidget(t)
            header.addStretch()

            status_txt = "✅ COMPLETED" if q["completed"] else f"+{q['xp_reward']} XP"
            status_color = "#10b981" if q["completed"] else "#facc15"
            s = QLabel(status_txt)
            s.setStyleSheet(f"font-weight: 800; font-size: 11px; color: {status_color};")
            header.addWidget(s)
            cl.addLayout(header)

            desc = QLabel(q["description"])
            desc.setStyleSheet("font-size: 12px; color: #94a3b8;")
            cl.addWidget(desc)

            pb = QProgressBar()
            pb.setRange(0, q["target"])
            pb.setValue(q["progress"])
            pb.setFormat(f"{q['progress']} / {q['target']}")
            if q["completed"]:
                pb.setStyleSheet("QProgressBar::chunk { background-color: #10b981; }")
            cl.addWidget(pb)

            self.quests_layout.addWidget(card)

        self.quests_layout.addStretch()

    def _refresh_logs(self):
        while self.log_layout.count():
            item = self.log_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        logs = self.game.get_recent_logs(limit=15)
        for log in logs:
            ts = log["timestamp"]
            try:
                time_part = datetime.fromisoformat(ts).strftime("%H:%M:%S")
            except Exception:
                time_part = ts

            line = QLabel(f"[{time_part}] {log['description']}")
            line.setStyleSheet("font-size: 12px; color: #cbd5e1; padding: 2px 0;")
            self.log_layout.addWidget(line)

        self.log_layout.addStretch()

    def _refresh_achievements(self):
        while self.ach_layout.count():
            item = self.ach_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        achievements = self.game.get_achievements()
        for ach in achievements:
            badge = QLabel(ach["icon"])
            badge.setToolTip(f"{ach['name']}\n{ach['description']}\n{'Unlocked ✅' if ach['unlocked'] else 'Locked 🔒'}")
            badge.setAlignment(Qt.AlignCenter)
            bg = "#065f46" if ach["unlocked"] else "#1e293b"
            border = "#10b981" if ach["unlocked"] else "#334155"
            badge.setStyleSheet(
                f"background-color: {bg}; border: 1px solid {border}; border-radius: 6px; "
                f"font-size: 18px; padding: 6px 10px;"
            )
            self.ach_layout.addWidget(badge)
        self.ach_layout.addStretch()

    def _refresh_missions(self):
        while self.missions_layout.count():
            item = self.missions_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        sessions = status_store.get_sessions()
        self.session_count_label.setText(f"{len(sessions)} Active")

        if not sessions:
            empty = QLabel("No active AI coding sessions. Start Claude Code or Antigravity to begin!")
            empty.setStyleSheet("color: #64748b; font-size: 13px; padding: 30px; font-style: italic;")
            empty.setAlignment(Qt.AlignCenter)
            self.missions_layout.addWidget(empty)
            return

        for s in sessions:
            card = QFrame()
            is_perm = s.display_status == "permission"
            border_col = "#f59e0b" if is_perm else "#334155"
            card.setStyleSheet(
                f"QFrame {{ background-color: #1e293b; border: 1px solid {border_col}; border-radius: 8px; padding: 12px; }}"
            )
            cl = QVBoxLayout(card)
            cl.setSpacing(6)

            top = QHBoxLayout()
            proj = QLabel(f"📂 {s.project or 'Unnamed Project'}")
            proj.setStyleSheet("font-size: 14px; font-weight: 800; color: #f8fafc;")
            top.addWidget(proj)

            tool_badge = QLabel("Google Antigravity" if s.tool == "antigravity" else "Claude Code")
            tool_badge.setStyleSheet(
                "background-color: #0f172a; border-radius: 4px; padding: 2px 6px; font-size: 11px; font-weight: 700; color: #38bdf8;"
            )
            top.addWidget(tool_badge)
            top.addStretch()

            st = QLabel(s.display_status.upper())
            st_color = "#f59e0b" if is_perm else ("#10b981" if s.display_status == "running" else "#94a3b8")
            st.setStyleSheet(f"font-weight: 800; font-size: 11px; color: {st_color};")
            top.addWidget(st)
            cl.addLayout(top)

            # Task text
            task_txt = s.task or s.prompt or ""
            if task_txt:
                t_lbl = QLabel(task_txt)
                t_lbl.setWordWrap(True)
                t_lbl.setStyleSheet("font-size: 12px; color: #cbd5e1;")
                cl.addWidget(t_lbl)

            # Tool detail
            if s.current_tool:
                tool_info = QLabel(f"⚙️ Tool: {s.current_tool} — {s.current_tool_detail}")
                tool_info.setStyleSheet("font-size: 11px; color: #94a3b8; font-family: monospace;")
                cl.addWidget(tool_info)

            # Permission Approvals (1-Click)
            if is_perm and not permission_delivery.is_remotely_answerable(s):
                # No hook is waiting for a response file (old hook install, or
                # the widget wasn't up when the prompt fired): nothing can be
                # answered from here, and typing into the terminal for the
                # user was removed because it can hit the wrong tab/window.
                p_box = QFrame()
                p_box.setStyleSheet("background-color: #0f172a; border: 1px solid #f59e0b; border-radius: 6px; padding: 8px;")
                pl = QHBoxLayout(p_box)
                pl.addWidget(QLabel("⚠️ Answer this prompt in the terminal."))
                pl.addStretch()
                btn_focus = QPushButton("🖥️ Focus terminal")
                btn_focus.clicked.connect(
                    lambda _, sess=s: permission_delivery.focus_terminal(sess)
                )
                pl.addWidget(btn_focus)
                cl.addWidget(p_box)
            elif is_perm:
                p_box = QFrame()
                p_box.setStyleSheet("background-color: #0f172a; border: 1px solid #f59e0b; border-radius: 6px; padding: 8px;")
                pl = QHBoxLayout(p_box)
                p_label = QLabel("⚠️ Tool execution requires your approval:")
                pl.addWidget(p_label)
                pl.addStretch()

                btn_allow = QPushButton("✅ Approve")
                btn_allow.setProperty("class", "primary")
                pl.addWidget(btn_allow)

                btn_deny = QPushButton("❌ Deny")
                btn_deny.setProperty("class", "danger")
                pl.addWidget(btn_deny)

                controls = (p_label, btn_allow, btn_deny)
                btn_allow.clicked.connect(
                    lambda _, sess=s, c=controls: self._deliver_permission(sess, "allow", c)
                )
                btn_deny.clicked.connect(
                    lambda _, sess=s, c=controls: self._deliver_permission(sess, "deny", c)
                )

                cl.addWidget(p_box)

            self.missions_layout.addWidget(card)

        self.missions_layout.addStretch()

    def _deliver_permission(self, session, decision, controls=None):
        """Delivers via permission_delivery off the GUI thread. XP is only
        awarded once the answer actually reached the session; a failure is
        shown on the card and its buttons come back for a retry."""
        if controls is not None:
            for widget in controls[1:]:
                widget.setEnabled(False)

        def _on_done(result):
            if result.ok:
                self.game.add_xp(10, f"Reviewed permission for {session.project}")
                self.refresh_all()
                return
            if controls is None:
                return
            label, *buttons = controls
            # Widgets may already be gone if the missions list was rebuilt
            # while delivery ran; the relay swallows that RuntimeError.
            label.setText(f"⚠️ Delivery failed ({result.status}): {result.detail}")
            for widget in buttons:
                widget.setEnabled(True)

        deliver_in_background(session, decision, _on_done)

    def _refresh_brain(self):
        profile = memory.get_full_profile()
        dna = memory.get_dev_dna_profile()

        # Update DNA frame
        while self.dna_layout.count():
            item = self.dna_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        langs = ", ".join(dna.get("languages", [])) or "Python, TypeScript"
        frameworks = ", ".join(dna.get("frameworks", [])[:10]) or "PySide6, FastAPI, pytest"
        tools = ", ".join(dna.get("tools", [])) or "git, docker, ollama"

        l1 = QLabel(f"💻 Languages: {langs}")
        l1.setStyleSheet("color: #f8fafc; font-weight: 600;")
        l2 = QLabel(f"📦 Frameworks: {frameworks}")
        l2.setStyleSheet("color: #cbd5e1;")
        l3 = QLabel(f"🛠️ Toolchain: {tools}")
        l3.setStyleSheet("color: #cbd5e1;")

        self.dna_layout.addWidget(l1)
        self.dna_layout.addWidget(l2)
        self.dna_layout.addWidget(l3)

        # Update Facts table
        facts = memory.get_user_facts()
        self.facts_table.setRowCount(len(facts))
        for row, f in enumerate(facts):
            item_id = QTableWidgetItem(str(f.get("id", "")))
            item_id.setFlags(item_id.flags() ^ Qt.ItemIsEditable)

            item_cat = QTableWidgetItem(f.get("category", ""))
            item_cat.setFlags(item_cat.flags() ^ Qt.ItemIsEditable)

            item_fact = QTableWidgetItem(f.get("fact", ""))
            item_fact.setFlags(item_fact.flags() ^ Qt.ItemIsEditable)

            self.facts_table.setItem(row, 0, item_id)
            self.facts_table.setItem(row, 1, item_cat)
            self.facts_table.setItem(row, 2, item_fact)

            btn_del = QPushButton("Delete")
            btn_del.setStyleSheet("padding: 2px 8px; font-size: 11px;")
            btn_del.clicked.connect(lambda _, fid=f.get("id"): self._delete_fact(fid))
            self.facts_table.setCellWidget(row, 3, btn_del)

    def _delete_fact(self, fact_id):
        if fact_id and memory.delete_user_fact(fact_id):
            self._refresh_brain()

    def _refresh_health(self):
        vitals = health_manager.get_health_summary()
        self.val_focus_streak.setText(f"{vitals['focus_streak_mins']} min")
        self.val_focus_total.setText(f"{vitals['total_focus_mins_today']} min")
        self.val_breaks.setText(str(vitals["breaks_count"]))
        self.val_water.setText(f"{vitals['water_count']} glasses")

        wake = vitals.get("wake_time") or "Pending morning wake"
        sleep = vitals.get("sleep_time") or "Tracking"
        rest = f"{vitals['rest_hours']} hrs" if vitals.get("rest_hours") is not None else "Calculating"
        deficit = "⚠️ Sleep Deficit Detected (<6.5h)" if vitals.get("sleep_deficit") else "Optimal Rest Zone 🟢"

        self.sleep_info_label.setText(
            f"• Wake Time: {wake}\n"
            f"• Prior Bedtime: {sleep}\n"
            f"• Estimated Sleep Duration: {rest}\n"
            f"• Circadian Status: {deficit}"
        )

    # =========================================================================
    # GEOMETRY PERSISTENCE & CLOSE EVENT
    # =========================================================================
    def _load_geometry(self):
        if WINDOW_STATE_FILE.exists():
            try:
                data = json.loads(WINDOW_STATE_FILE.read_text(encoding="utf-8"))
                self.setGeometry(data.get("x", 150), data.get("y", 150), data.get("w", 960), data.get("h", 680))
                return
            except Exception:
                pass
        self.resize(960, 680)

    def closeEvent(self, event):
        try:
            WINDOW_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            data = {"x": self.x(), "y": self.y(), "w": self.width(), "h": self.height()}
            WINDOW_STATE_FILE.write_text(json.dumps(data), encoding="utf-8")
        except Exception:
            pass
        super().closeEvent(event)


def run_standalone():
    """Runs GameWindow with single-instance lock."""
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Baymax Game Companion")

    # Try connecting to existing local server
    socket = QLocalSocket()
    socket.connectToServer(SINGLE_INSTANCE_SERVER_NAME)
    if socket.waitForConnected(200):
        # Already running: trigger window focus and exit
        socket.write(b"SHOW")
        socket.waitForBytesWritten(100)
        socket.disconnectFromServer()
        sys.exit(0)

    # Start single-instance server
    server = QLocalServer()
    server.removeServer(SINGLE_INSTANCE_SERVER_NAME)
    server.listen(SINGLE_INSTANCE_SERVER_NAME)

    window = GameWindow()

    def handle_connection():
        client_sock = server.nextPendingConnection()
        if client_sock:
            client_sock.waitForReadyRead(100)
            window.showNormal()
            window.raise_()
            window.activateWindow()
            client_sock.disconnectFromServer()

    server.newConnection.connect(handle_connection)
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    run_standalone()
