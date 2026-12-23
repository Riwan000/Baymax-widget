"""Generates the updated docs/screenshot.png with Emerald UI and all Rafiq companion states."""

import sys
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import (
    QImage,
    QPixmap,
    QPainter,
    QColor,
    QFont,
    QPen,
)
from PySide6.QtCore import Qt, QRectF, QPoint

import status_store
from status_store import Session
from ui.main_window import MainWindow
from ui.permission_popup import PermissionPopup
from ui.avatar_window import AvatarWindow


def _pose(avatar, ticks):
    """Plays the 3D clips forward to a livelier frame than the first one."""
    if avatar._sprites is not None:
        avatar._director.ensure_started(avatar._state, avatar._transition_prog)
        for _ in range(ticks):
            avatar._director.advance(avatar._state, 1, avatar._transition_prog)


def generate():
    app = QApplication.instance() or QApplication(sys.argv)

    import time
    now = time.time()

    sessions = [
        Session(
            session_id="s1",
            project="HireHoo",
            cwd="C:/HireHoo",
            task="run git push",
            status="permission",
            display_status="permission",
            started_at=now - 120,
            updated_at=now - 35,
            alert="Claude needs your permission to run git push",
            alert_full="Claude needs your permission to run git push to origin master",
            alert_choices=["allow", "always", "deny"],
            # A hook is waiting on this prompt, so the card shows answer
            # buttons rather than "answer in the terminal".
            perm_request_id="0123456789abcdef0123456789abcdef",
            tokens_in=9300,
            tokens_out=400,
            context_tokens=134000,
            tool="claude",
            model="Sonnet 3.7",
        ),
        Session(
            session_id="s2",
            project="widget",
            cwd="C:/widget",
            task="Editing README.md",
            status="running",
            display_status="running",
            started_at=now - 60,
            updated_at=now - 2,
            current_tool="replace_file_content",
            current_tool_detail="Editing README.md",
            tokens_in=3200,
            tokens_out=150,
            context_tokens=86000,
            tool="antigravity",
            model="Gemini 2.5 Pro",
        ),
        Session(
            session_id="s3",
            project="alook",
            cwd="C:/alook",
            task="Editing fariz-roadmap.md",
            status="running",
            display_status="running",
            started_at=now - 90,
            updated_at=now - 15,
            current_tool="Edit",
            current_tool_detail="Editing fariz-roadmap.md",
            tokens_in=1300,
            tokens_out=220,
            context_tokens=96000,
            tool="claude",
            model="Opus 3.5",
        ),
        Session(
            session_id="s4",
            project="claude-tools",
            cwd="C:/claude-tools",
            task="Refactored hook telemetry and process tree resolution",
            status="finished",
            display_status="finished",
            started_at=now - 600,
            updated_at=now - 300,
            tokens_in=7600,
            tokens_out=890,
            context_tokens=42000,
            tool="claude",
            model="Haiku 3.5",
        ),
    ]
    status_store.get_sessions = lambda: sessions

    # 1. Main Window
    win = MainWindow()
    win.refresh()
    win.setFixedWidth(510)
    win.adjustSize()
    win_pix = QPixmap(win.size())
    win_pix.fill(Qt.transparent)
    win.render(win_pix)

    # 2. Permission Popup (Top Right)
    pop = PermissionPopup([sessions[0]])
    pop.setFixedWidth(max(340, pop.minimumSizeHint().width()))
    pop.adjustSize()
    pop_pix = QPixmap(pop.size())
    pop_pix.fill(Qt.transparent)
    pop.render(pop_pix)

    # 3. Armored Flight Rafiq (Underneath Permission Popup)
    av_mech = AvatarWindow()
    av_mech._state = "permission"
    av_mech._frame = 10
    av_mech.set_bubble_visible(False)
    _pose(av_mech, 24)
    mech_pix = QPixmap(av_mech.size())
    mech_pix.fill(Qt.transparent)
    av_mech.render(mech_pix)

    # 4. Avatar Normal / Working (Bottom Left)
    av_work = AvatarWindow()
    av_work._state = "working"
    av_work._frame = 24
    av_work._current_task_icon = "⚡"
    av_work._current_task_text = "widget [Antigravity]"
    av_work._current_task_sub = "Updating README.md"
    _pose(av_work, 20)
    work_pix = QPixmap(av_work.size())
    work_pix.fill(Qt.transparent)
    av_work.render(work_pix)

    # 5. Avatar Box Sleeping (Bottom Center)
    av_box = AvatarWindow()
    av_box._state = "in_box_sleeping"
    av_box._frame = 28
    av_box._current_task_icon = "💤"
    av_box._current_task_text = "Recharge Station"
    av_box._current_task_sub = "Sleeping & charging"
    _pose(av_box, 5)
    box_pix = QPixmap(av_box.size())
    box_pix.fill(Qt.transparent)
    av_box.render(box_pix)

    # Canvas setup
    CANVAS_W = max(920, 560 + pop.width() + 20)
    CANVAS_H = 590

    img = QImage(CANVAS_W, CANVAS_H, QImage.Format_ARGB32)
    img.fill(QColor("#020b08"))

    painter = QPainter(img)
    painter.setRenderHint(QPainter.Antialiasing)

    # Grid lines
    pen_grid = QPen(QColor(0, 168, 107, 16))
    pen_grid.setWidth(1)
    painter.setPen(pen_grid)
    for x in range(0, CANVAS_W, 24):
        painter.drawLine(x, 0, x, CANVAS_H)
    for y in range(0, CANVAS_H, 24):
        painter.drawLine(0, y, CANVAS_W, y)

    # Positions
    win_x = 24
    win_y = 24
    painter.drawPixmap(win_x, win_y, win_pix)

    pop_x = 560
    pop_y = 28
    painter.drawPixmap(pop_x, pop_y, pop_pix)

    mech_x = pop_x + (pop.width() - av_mech.width()) // 2
    mech_y = pop_y + pop.height() + 16
    painter.drawPixmap(mech_x, mech_y, mech_pix)

    # Dashed connection line from popup to Rafiq
    pen_dash = QPen(QColor(0, 168, 107, 140), 1, Qt.DashLine)
    painter.setPen(pen_dash)
    painter.drawLine(pop_x + pop.width() // 2, pop_y + pop.height(), mech_x + av_mech.width() // 2, mech_y + 12)

    # Mech caption
    font_cap = QFont("Segoe UI", 9)
    font_cap.setBold(True)
    painter.setFont(font_cap)
    painter.setPen(QColor("#5eead4"))
    painter.drawText(
        QRectF(pop_x - 30, mech_y + av_mech.height() - 4, pop.width() + 60, 22),
        Qt.AlignCenter,
        "Alert Mode: Maroon Armour & 1-Click Popup",
    )

    # Bottom mascots
    work_x = 55
    work_y = win_y + win.height() + 25
    painter.drawPixmap(work_x, work_y, work_pix)

    font_subcap = QFont("Segoe UI", 8)
    font_subcap.setBold(True)
    painter.setFont(font_subcap)
    painter.setPen(QColor("#a7f3d0"))
    painter.drawText(
        QRectF(work_x - 20, work_y + av_work.height() + 2, av_work.width() + 40, 20),
        Qt.AlignCenter,
        "Working Mode",
    )

    box_x = 300
    box_y = work_y
    painter.drawPixmap(box_x, box_y, box_pix)
    painter.drawText(
        QRectF(box_x - 20, box_y + av_box.height() + 2, av_box.width() + 40, 20),
        Qt.AlignCenter,
        "Recharge Station (Idle Sleep)",
    )

    painter.end()

    img.save("docs/screenshot.png")
    print("Screenshot saved to docs/screenshot.png successfully!")


if __name__ == "__main__":
    generate()
