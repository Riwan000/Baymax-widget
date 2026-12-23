"""Excalidraw diagram cluster finder and PNG screenshot renderer.

Extracts and renders specific diagram regions (vector shapes, arrows, text, and
embedded images) from local excalidraw-storage.json into crisp PNG bytes so
Rafiq can share visual screenshots on Telegram without external Node/browser
dependencies. Uses PySide6 QImage/QPainter only (safe off the GUI thread).
"""

import base64
import json
import math
import re

from companion.brain import knowledge

# Words that signal the user wants a visual screenshot/diagram rather than being
# part of the diagram's topic name.
_SCREENSHOT_INTENT_WORDS = frozenset({
    "diagram", "diagrams", "draw", "drawing", "flowchart", "graph", "image",
    "img", "pic", "picture", "png", "render", "screenshot", "screenshots",
    "send", "share", "show", "snap", "snapshot", "ss", "visual",
})

_SCREENSHOT_TRIGGER_PATTERNS = (
    re.compile(r"\b(screenshot|screenshots|ss|snapshot|snap)\b", re.IGNORECASE),
    re.compile(
        r"\b(send|share|show|give|get|fetch|pull|export|render)\b.{0,40}\b(diagram|diagrams|image|picture|pic|visual|flowchart|chart|canvas|drawing)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(diagram|diagrams|image|picture|pic|flowchart)\b.{0,30}\b(from|in|on|of)\b",
        re.IGNORECASE,
    ),
)

_FOLLOWUP_TRIGGER_RE = re.compile(
    r"^\s*(yes|yep|yeah|sure|ok|okay|please|do it|go ahead|send it|share it|send the diagram|send the ss|send screenshot|show me|show it)\b[!.\s]*$",
    re.IGNORECASE,
)


def is_screenshot_request(text):
    """True when a natural-language message asks for an Excalidraw screenshot or diagram."""
    if not text:
        return False
    s = str(text).strip()
    return any(p.search(s) for p in _SCREENSHOT_TRIGGER_PATTERNS)


def is_affirmative_followup(text):
    """True for short replies like 'yes' or 'send the diagram' referencing the previous turn."""
    if not text:
        return False
    return bool(_FOLLOWUP_TRIGGER_RE.match(str(text).strip()))


def _extract_topic_keywords(query, page_name=None):
    """Extracts diagram topic keywords, stripping screenshot-intent and page-name tokens."""
    base_kws = knowledge.extract_keywords(query)
    page_tokens = set(knowledge.extract_keywords(page_name)) if page_name else set()
    topic = [
        kw for kw in base_kws
        if kw not in _SCREENSHOT_INTENT_WORDS and kw not in page_tokens
    ]
    return topic


def _element_bbox(el):
    """Computes (x1, y1, x2, y2) canvas bounding box for any Excalidraw element."""
    x = float(el.get("x") or 0.0)
    y = float(el.get("y") or 0.0)
    etype = el.get("type") or ""

    if etype in ("arrow", "line", "freedraw"):
        pts = el.get("points") or []
        if pts:
            xs = [x + float(pt[0]) for pt in pts if isinstance(pt, (list, tuple)) and len(pt) >= 2]
            ys = [y + float(pt[1]) for pt in pts if isinstance(pt, (list, tuple)) and len(pt) >= 2]
            if xs and ys:
                return (min(xs), min(ys), max(xs), max(ys))

    w = float(el.get("width") or 0.0)
    h = float(el.get("height") or 0.0)
    x1, x2 = (x, x + w) if w >= 0 else (x + w, x)
    y1, y2 = (y, y + h) if h >= 0 else (y + h, y)
    return (x1, y1, x2, y2)


def _boxes_close(a, b, gap):
    """True if two axis-aligned boxes overlap or lie within `gap` pixels."""
    return not (
        a[2] + gap < b[0]
        or b[2] + gap < a[0]
        or a[3] + gap < b[1]
        or b[3] + gap < a[1]
    )


def _cluster_elements(elements, gap=350.0):
    """Groups elements on an infinite Excalidraw canvas into spatial diagram clusters.

    Infinite canvases often hold unrelated sections 5,000-40,000px apart; clustering
    lets us crop cleanly to the requested diagram instead of shrinking the whole page.
    """
    n = len(elements)
    if n == 0:
        return []

    bboxes = [_element_bbox(el) for el in elements]
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[ri] = rj

    id_to_idx = {}
    group_to_idx = {}
    for idx, el in enumerate(elements):
        eid = el.get("id")
        if eid:
            id_to_idx[eid] = idx
        for gid in el.get("groupIds") or []:
            if gid in group_to_idx:
                union(idx, group_to_idx[gid])
            else:
                group_to_idx[gid] = idx

    # Link explicit bindings (text in containers, arrows attached to shapes)
    for idx, el in enumerate(elements):
        cid = el.get("containerId")
        if cid and cid in id_to_idx:
            union(idx, id_to_idx[cid])
        for b in el.get("boundElements") or []:
            if isinstance(b, dict) and b.get("id") in id_to_idx:
                union(idx, id_to_idx[b["id"]])
        for key in ("startBinding", "endBinding"):
            binding = el.get(key)
            if isinstance(binding, dict) and binding.get("elementId") in id_to_idx:
                union(idx, id_to_idx[binding["elementId"]])

    # Link spatially adjacent elements belonging to the same diagram
    for i in range(n):
        bi = bboxes[i]
        for j in range(i + 1, n):
            if find(i) == find(j):
                continue
            if _boxes_close(bi, bboxes[j], gap):
                union(i, j)

    groups = {}
    for idx in range(n):
        root = find(idx)
        groups.setdefault(root, []).append(idx)

    clusters = []
    for indices in groups.values():
        # Preserve original Excalidraw z-order inside each cluster
        indices.sort()
        c_els = [elements[i] for i in indices]
        c_boxes = [bboxes[i] for i in indices]
        x1 = min(b[0] for b in c_boxes)
        y1 = min(b[1] for b in c_boxes)
        x2 = max(b[2] for b in c_boxes)
        y2 = max(b[3] for b in c_boxes)
        texts = []
        visual_count = 0
        for el in c_els:
            et = el.get("type")
            if et == "text":
                t = str(el.get("originalText") or el.get("text") or "").strip()
                if t:
                    texts.append(t)
            elif et in ("rectangle", "ellipse", "diamond", "arrow", "line", "freedraw", "image"):
                visual_count += 1
        clusters.append({
            "elements": c_els,
            "bbox": (x1, y1, x2, y2),
            "texts": texts,
            "text_blob": "\n".join(texts).lower(),
            "visual_count": visual_count,
        })

    return clusters


def _find_matching_page_and_cluster(raw, query, page_hint=None):
    """Locates the best (page_dict, cluster_dict, title_label) for a user query."""
    pages = [p for p in (raw.get("pages") or []) if isinstance(p, dict)]
    if not pages:
        return None, None, ""

    q_lower = str(query or "").lower()
    target_page = None

    if page_hint:
        hint_lower = str(page_hint).strip().lower()
        for p in pages:
            pname = str(p.get("name") or "").strip().lower()
            if pname == hint_lower or hint_lower in pname:
                target_page = p
                break

    if target_page is None:
        best_len = 0
        for p in pages:
            pname = str(p.get("name") or "").strip().lower()
            if len(pname) >= 2 and knowledge._keyword_in_text(pname, q_lower) and len(pname) > best_len:
                target_page = p
                best_len = len(pname)

    candidate_pages = [target_page] if target_page is not None else pages
    page_name_for_strip = target_page.get("name") if target_page is not None else None
    topic_kws = _extract_topic_keywords(query, page_name=page_name_for_strip)

    best_score = -1
    best_match = (None, None, "")

    for pg in candidate_pages:
        active_els = [
            e for e in (pg.get("elements") or [])
            if isinstance(e, dict) and not e.get("isDeleted")
        ]
        if not active_els:
            continue

        clusters = _cluster_elements(active_els)
        for cl in clusters:
            blob = cl["text_blob"]
            score = 0

            if topic_kws:
                matched_kws = 0
                for kw in topic_kws:
                    if knowledge._keyword_in_text(kw, blob):
                        score += 10
                        matched_kws += 1
                    elif len(kw) >= 4 and kw.rstrip("s") in blob:
                        score += 8
                        matched_kws += 1
                if matched_kws == 0:
                    continue
                # Prefer clusters that actually contain shapes/arrows/images over plain text blocks
                if cl["visual_count"] > 0:
                    score += 4
                # Bonus for larger, richer diagram clusters
                score += min(cl["visual_count"], 20) * 0.2
            else:
                # No specific topic — pick the richest visual cluster on the requested page
                if target_page is None:
                    continue
                score = cl["visual_count"] * 2 + len(cl["elements"]) * 0.1

            if score > best_score:
                best_score = score
                # Pick a clean short caption label (prefer largest-font text heading)
                label = _pick_cluster_title(cl, pg.get("name") or "Excalidraw")
                best_match = (pg, cl, label)

    return best_match


def _pick_cluster_title(cluster, fallback_page_name):
    """Selects the most prominent text heading inside a cluster for the photo caption."""
    best_fs = -1.0
    best_txt = ""
    for el in cluster["elements"]:
        if el.get("type") != "text":
            continue
        txt = str(el.get("originalText") or el.get("text") or "").strip()
        if not txt:
            continue
        first_line = txt.splitlines()[0].strip()
        fs = float(el.get("fontSize") or 16.0)
        if 2 <= len(first_line) <= 70 and fs > best_fs:
            best_fs = fs
            best_txt = first_line
    return best_txt or fallback_page_name


def _ensure_qt_app():
    """Ensures a QGuiApplication exists so QImage/QFont rendering works headless too."""
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication.instance()
    if app is None:
        app = QGuiApplication([])
    return app


def _parse_color(color_str, default=None):
    from PySide6.QtGui import QColor

    if not color_str or str(color_str).lower() == "transparent":
        return None
    c = QColor(str(color_str))
    if not c.isValid():
        return QColor(default) if default else None
    return c


def _draw_arrowhead(painter, tip_x, tip_y, from_x, from_y, stroke_width, color, head_type="arrow"):
    """Draws a clean Excalidraw-style arrowhead at (tip_x, tip_y)."""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QBrush, QPen, QPolygonF

    dx = tip_x - from_x
    dy = tip_y - from_y
    length = math.hypot(dx, dy)
    if length < 1e-3:
        return

    angle = math.atan2(dy, dx)
    head_len = max(12.0, stroke_width * 5.0)
    spread = math.radians(26.0)

    p1 = QPointF(
        tip_x - head_len * math.cos(angle - spread),
        tip_y - head_len * math.sin(angle - spread),
    )
    p2 = QPointF(
        tip_x - head_len * math.cos(angle + spread),
        tip_y - head_len * math.sin(angle + spread),
    )
    tip = QPointF(tip_x, tip_y)

    pen = QPen(color, max(1.5, stroke_width))
    pen.setCapStyle(pen.capStyle())
    painter.setPen(pen)

    if head_type == "triangle":
        painter.setBrush(QBrush(color))
        painter.drawPolygon(QPolygonF([tip, p1, p2]))
    else:
        painter.drawLine(tip, p1)
        painter.drawLine(tip, p2)


def _decode_data_url(data_url):
    """Decodes a base64 data:image/...;base64,... URL into raw image bytes."""
    if not data_url or "," not in data_url:
        return None
    try:
        _, b64 = data_url.split(",", 1)
        return base64.b64decode(b64)
    except Exception:
        return None


def _render_cluster_to_png_bytes(cluster, page_files, max_dim=2200, padding=56.0):
    """Renders an Excalidraw cluster (shapes, arrows, text, embedded images) to PNG bytes."""
    from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
    from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPolygonF

    _ensure_qt_app()

    x1, y1, x2, y2 = cluster["bbox"]
    content_w = max(100.0, x2 - x1)
    content_h = max(100.0, y2 - y1)

    total_w = content_w + padding * 2.0
    total_h = content_h + padding * 2.0

    scale = min(max_dim / total_w, max_dim / total_h, 2.0)
    scale = max(scale, 0.35)

    img_w = max(200, int(round(total_w * scale)))
    img_h = max(200, int(round(total_h * scale)))

    image = QImage(img_w, img_h, QImage.Format_ARGB32)
    image.fill(QColor("#ffffff"))

    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.TextAntialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

    painter.scale(scale, scale)
    painter.translate(-x1 + padding, -y1 + padding)

    for el in cluster["elements"]:
        etype = el.get("type") or ""
        x = float(el.get("x") or 0.0)
        y = float(el.get("y") or 0.0)
        w = float(el.get("width") or 0.0)
        h = float(el.get("height") or 0.0)
        angle = float(el.get("angle") or 0.0)
        opacity = max(0.0, min(1.0, float(el.get("opacity", 100)) / 100.0))
        stroke_w = max(1.0, float(el.get("strokeWidth") or 2.0))
        stroke_color = _parse_color(el.get("strokeColor"), "#1e1e1e") or QColor("#1e1e1e")
        bg_color = _parse_color(el.get("backgroundColor"))
        stroke_style = str(el.get("strokeStyle") or "solid").lower()

        painter.save()
        painter.setOpacity(opacity)

        if abs(angle) > 1e-4 and etype not in ("arrow", "line", "freedraw"):
            cx, cy = x + w / 2.0, y + h / 2.0
            painter.translate(cx, cy)
            painter.rotate(math.degrees(angle))
            painter.translate(-cx, -cy)

        pen = QPen(stroke_color, stroke_w)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        if stroke_style == "dashed":
            pen.setStyle(Qt.DashLine)
        elif stroke_style == "dotted":
            pen.setStyle(Qt.DotLine)

        if etype == "rectangle":
            rect = QRectF(x, y, w, h).normalized()
            painter.setPen(pen)
            painter.setBrush(QBrush(bg_color) if bg_color else Qt.NoBrush)
            if el.get("roundness"):
                r = min(rect.width(), rect.height()) * 0.08
                r = max(4.0, min(r, 24.0))
                painter.drawRoundedRect(rect, r, r)
            else:
                painter.drawRect(rect)

        elif etype == "ellipse":
            rect = QRectF(x, y, w, h).normalized()
            painter.setPen(pen)
            painter.setBrush(QBrush(bg_color) if bg_color else Qt.NoBrush)
            painter.drawEllipse(rect)

        elif etype == "diamond":
            rect = QRectF(x, y, w, h).normalized()
            cx = rect.center().x()
            cy = rect.center().y()
            poly = QPolygonF([
                QPointF(cx, rect.top()),
                QPointF(rect.right(), cy),
                QPointF(cx, rect.bottom()),
                QPointF(rect.left(), cy),
            ])
            painter.setPen(pen)
            painter.setBrush(QBrush(bg_color) if bg_color else Qt.NoBrush)
            painter.drawPolygon(poly)

        elif etype == "image":
            fid = el.get("fileId")
            fobj = (page_files or {}).get(fid) if fid else None
            raw_bytes = _decode_data_url((fobj or {}).get("dataURL") or "")
            if raw_bytes:
                sub_img = QImage.fromData(raw_bytes)
                if not sub_img.isNull():
                    rect = QRectF(x, y, w, h).normalized()
                    painter.drawImage(rect, sub_img)

        elif etype in ("arrow", "line"):
            pts = el.get("points") or []
            qpts = [
                QPointF(x + float(pt[0]), y + float(pt[1]))
                for pt in pts
                if isinstance(pt, (list, tuple)) and len(pt) >= 2
            ]
            if len(qpts) >= 2:
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                path = QPainterPath(qpts[0])
                if len(qpts) == 2 or not el.get("roundness"):
                    for pt in qpts[1:]:
                        path.lineTo(pt)
                else:
                    for i in range(1, len(qpts) - 1):
                        mid = QPointF(
                            (qpts[i].x() + qpts[i + 1].x()) / 2.0,
                            (qpts[i].y() + qpts[i + 1].y()) / 2.0,
                        )
                        path.quadTo(qpts[i], mid)
                    path.lineTo(qpts[-1])
                painter.drawPath(path)

                if etype == "arrow":
                    end_head = el.get("endArrowhead", "arrow")
                    if end_head:
                        _draw_arrowhead(
                            painter,
                            qpts[-1].x(), qpts[-1].y(),
                            qpts[-2].x(), qpts[-2].y(),
                            stroke_w, stroke_color, head_type=str(end_head),
                        )
                    start_head = el.get("startArrowhead")
                    if start_head:
                        _draw_arrowhead(
                            painter,
                            qpts[0].x(), qpts[0].y(),
                            qpts[1].x(), qpts[1].y(),
                            stroke_w, stroke_color, head_type=str(start_head),
                        )

        elif etype == "freedraw":
            pts = el.get("points") or []
            qpts = [
                QPointF(x + float(pt[0]), y + float(pt[1]))
                for pt in pts
                if isinstance(pt, (list, tuple)) and len(pt) >= 2
            ]
            if len(qpts) >= 2:
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                path = QPainterPath(qpts[0])
                for pt in qpts[1:]:
                    path.lineTo(pt)
                painter.drawPath(path)

        elif etype == "text":
            txt = str(el.get("text") or el.get("originalText") or "").rstrip()
            if txt:
                raw_fs = float(el.get("fontSize") or 18.0)
                # Segoe UI has ~8% taller line metrics than Excalidraw's default
                # font; slight downscale keeps multi-line cards inside their borders.
                font_size = max(6, int(round(raw_fs * 0.92)))
                font_family_id = el.get("fontFamily")
                family = "Cascadia Code" if font_family_id == 3 else "Segoe UI"
                font = QFont(family)
                font.setPixelSize(font_size)
                if raw_fs >= 40:
                    font.setBold(True)
                painter.setFont(font)
                painter.setPen(QPen(stroke_color))

                align_map = {
                    "left": Qt.AlignLeft,
                    "center": Qt.AlignHCenter,
                    "right": Qt.AlignRight,
                }
                valign_map = {
                    "top": Qt.AlignTop,
                    "middle": Qt.AlignVCenter,
                    "bottom": Qt.AlignBottom,
                }
                h_flag = align_map.get(str(el.get("textAlign") or "left").lower(), Qt.AlignLeft)
                v_flag = valign_map.get(str(el.get("verticalAlign") or "top").lower(), Qt.AlignTop)

                # Give text slightly wider horizontal slack (+14%) so Windows font
                # metrics never clip the last character of an Excalidraw label.
                box_w = max(w * 1.14, w + font_size * 0.8)
                box_h = max(h * 1.15, h + font_size * 0.5)
                dx_align = (box_w - w) / 2.0 if h_flag == Qt.AlignHCenter else 0.0
                dy_align = (box_h - h) / 2.0 if v_flag == Qt.AlignVCenter else 0.0
                rect = QRectF(x - dx_align, y - dy_align, box_w, box_h)
                painter.drawText(rect, h_flag | v_flag | Qt.TextWordWrap, txt)

        painter.restore()

    painter.end()

    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    ok = image.save(buf, "PNG")
    if not ok:
        return None, 0, 0
    return bytes(buf.data()), img_w, img_h


def render_excalidraw_screenshot(query, page_hint=None, storage_path=None):
    """Finds and renders the requested Excalidraw diagram/region as PNG bytes.

    Returns a dict:
        {"ok": True, "png_bytes": b"...", "page_name": "SWE", "title": "Transformers",
         "width": 2200, "height": 1180, "element_count": 81}
    or {"ok": False, "error": "..."}.
    """
    path = knowledge.get_excalidraw_storage_path() if storage_path is None else storage_path
    from pathlib import Path

    path = Path(path)
    if not path.exists() or not path.is_file():
        return {"ok": False, "error": "Excalidraw storage file not found on this PC."}

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        return {"ok": False, "error": f"Could not read Excalidraw storage: {e}"}

    pg, cluster, title = _find_matching_page_and_cluster(raw, query, page_hint=page_hint)
    if pg is None or cluster is None:
        return {"ok": False, "error": f"No matching Excalidraw diagram found for '{query}'."}

    png_bytes, img_w, img_h = _render_cluster_to_png_bytes(
        cluster,
        page_files=pg.get("files") or {},
    )
    if not png_bytes:
        return {"ok": False, "error": "Failed to encode Excalidraw diagram to PNG."}

    return {
        "ok": True,
        "png_bytes": png_bytes,
        "page_name": str(pg.get("name") or "Excalidraw"),
        "title": title,
        "width": img_w,
        "height": img_h,
        "element_count": len(cluster["elements"]),
    }
