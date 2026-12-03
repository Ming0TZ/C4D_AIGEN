"""Custom-drawn parts of the dialog: compact buttons, drop-down lists and checkboxes, the reference thumbnail strip,
the result preview and the run log."""
import ctypes
import ctypes.wintypes

import c4d

from . import layout

BG = c4d.Vector(0.09, 0.10, 0.12)
CELL_BG = c4d.Vector(0.14, 0.15, 0.18)
HIGHLIGHT = c4d.Vector(0.24, 0.56, 0.96)
TEXT = c4d.Vector(0.80, 0.82, 0.86)
HINT = c4d.Vector(0.50, 0.52, 0.56)
BUTTON = c4d.Vector(0.255, 0.26, 0.28)
BUTTON_HOVER = c4d.Vector(0.32, 0.33, 0.36)
BUTTON_OFF = c4d.Vector(0.21, 0.215, 0.23)
TEXT_OFF = c4d.Vector(0.45, 0.46, 0.49)
WHITE = c4d.Vector(1)
RADIUS = 4
CENTERED = c4d.DRAWTEXT_HALIGN_CENTER | c4d.DRAWTEXT_VALIGN_CENTER


def _fit(src_w, src_h, box_w, box_h):
    scale = min(float(box_w) / src_w, float(box_h) / src_h)
    w, h = max(1, int(src_w * scale)), max(1, int(src_h * scale))
    return w, h, (box_w - w) // 2, (box_h - h) // 2


def _is_left_click(msg):
    return msg[c4d.BFM_INPUT_DEVICE] == c4d.BFM_INPUT_MOUSE and msg[c4d.BFM_INPUT_CHANNEL] == c4d.BFM_INPUT_MOUSELEFT


def _clip_text(area, text, width):
    if area.DrawGetTextWidth(text) <= width:
        return text
    while text and area.DrawGetTextWidth(text + "…") > width:
        text = text[:-1]
    return text + "…"


def _cursor_on_screen():
    point = ctypes.wintypes.POINT()
    if not ctypes.windll.user32.GetCursorPos(ctypes.byref(point)):
        return None
    return point.x, point.y


def _control_height(area):
    """Height of the panel's compact controls: the font and a little air, lower than C4D's own gadgets (24 px)."""
    return max(18, area.DrawGetFontHeight() + 5)


def _paint_button(area, x1, y1, x2, y2, label, enabled=True, hover=False, pressed=False):
    if not enabled:
        fill, text = BUTTON_OFF, TEXT_OFF
    elif pressed:
        fill, text = HIGHLIGHT, WHITE
    elif hover:
        fill, text = BUTTON_HOVER, WHITE
    else:
        fill, text = BUTTON, TEXT
    area.DrawSetPen(fill)
    area.DrawRoundedRectangle(x1, y1, x2, y2, RADIUS, RADIUS)
    area.DrawSetTextCol(text, c4d.COLOR_TRANS)
    area.DrawText(_clip_text(area, label, x2 - x1 - 3), (x1 + x2 + 1) // 2, (y1 + y2 + 1) // 2, CENTERED)


def _draw_checkbox(area, x, y, size, checked, hover=False):
    area.DrawSetPen(HIGHLIGHT if checked else BG)
    area.DrawRectangle(x, y, x + size - 1, y + size - 1)
    area.DrawSetPen(WHITE if checked or hover else TEXT)
    area.DrawFrame(x, y, x + size - 1, y + size - 1)
    if checked:
        tick = [(x + round(size * fx), y + round(size * fy)) for fx, fy in ((0.2, 0.5), (0.4, 0.7), (0.75, 0.25))]
        for dy in (0, 1):
            for (ax, ay), (bx, by) in zip(tick, tick[1:]):
                area.DrawLine(ax, ay + dy, bx, by + dy)


def _draw_arrow(area, cx, cy, color):
    """A small triangle pointing down, centred on (cx, cy)."""
    area.DrawSetPen(color)
    for row in range(4):
        area.DrawLine(cx - 3 + row, cy - 2 + row, cx + 3 - row, cy - 2 + row)


class _HoverArea(c4d.gui.GeUserArea):
    """A drawn control that lights up the part under the mouse and can show a tooltip for it.

    C4D tells a Python user area when the cursor moves over it but never when it leaves, so while a part is lit the
    area polls the cursor until it has gone.
    """

    HOVER_POLL_MS = 100

    def __init__(self):
        super().__init__()
        self._hover = None

    def _part_at(self, x, y):
        """The part at local (x, y) that reacts to the mouse, or None."""
        return None

    def _tooltip(self, part):
        return ""

    def _part_under_cursor(self):
        cursor, origin = _cursor_on_screen(), self.Local2Screen()
        if cursor is None or origin is None:
            return None
        x, y = cursor[0] - origin["x"], cursor[1] - origin["y"]
        if 0 <= x < self.GetWidth() and 0 <= y < self.GetHeight():
            return self._part_at(x, y)
        return None

    def _set_hover(self, part):
        if part != self._hover:
            self._hover = part
            self.Redraw()
        self.SetTimer(self.HOVER_POLL_MS if part is not None else 0)

    def Timer(self, msg):
        self._set_hover(self._part_under_cursor())

    def Message(self, msg, result):
        if msg.GetId() == c4d.BFM_GETCURSORINFO:
            part = self._part_under_cursor()
            self._set_hover(part)
            tip = self._tooltip(part) if part is not None else ""
            if tip:
                result.SetId(c4d.BFM_GETCURSORINFO)
                result.SetString(c4d.RESULT_BUBBLEHELP, tip)
            return True
        return c4d.gui.GeUserArea.Message(self, msg, result)


class ButtonBar(_HoverArea):
    """A row of compact flat buttons drawn by the panel, with the label centred both ways.

    C4D's own buttons cannot be made lower and draw Chinese labels a little off centre, so the main panel uses these.
    """

    PAD_X, GAP = 10, 4

    def __init__(self, buttons):
        """buttons: [(command id, label, tooltip, grows)]; buttons that grow share the spare width."""
        super().__init__()
        self._buttons = list(buttons)
        self._enabled = {button[0]: True for button in self._buttons}
        self._pressed = None
        self.on_click = None

    def ids(self):
        return [button[0] for button in self._buttons]

    def set_enabled(self, cid, enabled):
        if self._enabled.get(cid) != bool(enabled):
            self._enabled[cid] = bool(enabled)
            self.Redraw()

    def _natural(self):
        return [self.DrawGetTextWidth(label) + 2 * self.PAD_X for _cid, label, _tip, _grows in self._buttons]

    def GetMinSize(self):
        natural = self._natural()
        return sum(natural) + self.GAP * (len(natural) - 1), _control_height(self)

    def _layout(self, width):
        natural = self._natural()
        growing = [i for i, button in enumerate(self._buttons) if button[3]]
        widths = layout.share_width(natural, growing, width - sum(natural) - self.GAP * (len(natural) - 1))
        spans, left = [], 0
        for w in widths:
            spans.append((left, w))
            left += w + self.GAP
        return spans

    def _hit(self, x):
        for index, (left, w) in enumerate(self._layout(self.GetWidth())):
            if left <= x < left + w:
                return index
        return None

    def _part_at(self, x, y):
        index = self._hit(x)
        return self._buttons[index][0] if index is not None else None

    def _tooltip(self, cid):
        return next((tip for bid, _label, tip, _grows in self._buttons if bid == cid), "")

    def DrawMsg(self, x1, y1, x2, y2, msg):
        self.OffScreenOn()
        self.SetClippingRegion(x1, y1, x2, y2)
        width, height = self.GetWidth(), self.GetHeight()
        self.DrawSetPen(c4d.COLOR_BG)
        self.DrawRectangle(0, 0, width, height)
        for (cid, label, _tip, _grows), (left, w) in zip(self._buttons, self._layout(width)):
            _paint_button(self, left, 0, left + w - 1, height - 1, label, self._enabled[cid], cid == self._hover,
                          cid == self._pressed)

    def InputEvent(self, msg):
        if not _is_left_click(msg):
            return False
        index = self._hit(msg[c4d.BFM_INPUT_X] + self.Global2Local()["x"])
        if index is None:
            return True
        cid = self._buttons[index][0]
        if not self._enabled[cid]:
            return True
        self._pressed = cid
        self.Redraw()
        try:
            if self.on_click:
                self.on_click(cid)
        finally:
            self._pressed = None
            self.Redraw()
        return True


class Dropdown(_HoverArea):
    """A compact drop-down list drawn by the panel; a click opens C4D's popup menu with the items."""

    PAD_X, ARROW_W = 8, 14

    def __init__(self, items, selected=0, min_width=None, enabled=True, fit=()):
        """min_width: the narrowest it may get, clipping the label; None makes room for the longest item, including the
        labels in `fit` that set_items may bring later."""
        super().__init__()
        self._items = list(items)
        self._selected = max(0, min(int(selected), len(self._items) - 1))
        self._enabled = enabled
        self._min_width = min_width
        self._fit = list(fit)
        self.on_change = None

    @property
    def selected(self):
        return self._selected

    def set_items(self, items, selected=0):
        self._items = list(items)
        self._selected = max(0, min(int(selected), len(self._items) - 1))
        self.Redraw()

    def set_enabled(self, enabled):
        if enabled != self._enabled:
            self._enabled = enabled
            self.Redraw()

    def GetMinSize(self):
        width = self._min_width
        if width is None:
            labels = self._items + self._fit
            width = max([self.DrawGetTextWidth(label) for label in labels] or [0]) + 2 * self.PAD_X + self.ARROW_W
        return width, _control_height(self)

    def _part_at(self, x, y):
        return "box" if self._enabled else None

    def DrawMsg(self, x1, y1, x2, y2, msg):
        self.OffScreenOn()
        self.SetClippingRegion(x1, y1, x2, y2)
        width, height = self.GetWidth(), self.GetHeight()
        self.DrawSetPen(c4d.COLOR_BG)
        self.DrawRectangle(0, 0, width, height)
        if not self._enabled:
            fill, text = BUTTON_OFF, TEXT_OFF
        elif self._hover:
            fill, text = BUTTON_HOVER, WHITE
        else:
            fill, text = BUTTON, TEXT
        self.DrawSetPen(fill)
        self.DrawRoundedRectangle(0, 0, width - 1, height - 1, RADIUS, RADIUS)
        label = self._items[self._selected] if self._items else ""
        self.DrawSetTextCol(text, c4d.COLOR_TRANS)
        self.DrawText(_clip_text(self, label, width - 2 * self.PAD_X - self.ARROW_W), self.PAD_X, height // 2,
                      c4d.DRAWTEXT_VALIGN_CENTER)
        _draw_arrow(self, width - self.PAD_X - 3, height // 2, text)

    def InputEvent(self, msg):
        if not _is_left_click(msg):
            return False
        if not self._enabled or not self._items:
            return True
        menu = c4d.BaseContainer()
        for index, label in enumerate(self._items):
            # "&" starts C4D's menu codes, such as the "&c&" that ticks the current item.
            menu.InsData(c4d.FIRST_POPUP_ID + index,
                         label.replace("&", "＆") + ("&c&" if index == self._selected else ""))
        origin = self.Local2Screen()
        chosen = c4d.gui.ShowPopupDialog(cd=None, bc=menu, x=origin["x"], y=origin["y"] + self.GetHeight(),
                                         flags=c4d.POPUP_BELOW | c4d.POPUP_RIGHT)
        index = chosen - c4d.FIRST_POPUP_ID
        if 0 <= index < len(self._items) and index != self._selected:
            self._selected = index
            self.Redraw()
            if self.on_change:
                self.on_change()
        return True


class CheckBox(_HoverArea):
    """A compact checkbox and its label, drawn by the panel; a click anywhere on it toggles it."""

    BOX, GAP = 14, 5

    def __init__(self, label, checked=False):
        super().__init__()
        self._label = label
        self._checked = bool(checked)
        self.on_change = None

    @property
    def checked(self):
        return self._checked

    def GetMinSize(self):
        return self.BOX + self.GAP + self.DrawGetTextWidth(self._label) + 2, _control_height(self)

    def _part_at(self, x, y):
        return "box"

    def DrawMsg(self, x1, y1, x2, y2, msg):
        self.OffScreenOn()
        self.SetClippingRegion(x1, y1, x2, y2)
        width, height = self.GetWidth(), self.GetHeight()
        self.DrawSetPen(c4d.COLOR_BG)
        self.DrawRectangle(0, 0, width, height)
        _draw_checkbox(self, 0, (height - self.BOX) // 2, self.BOX, self._checked, bool(self._hover))
        self.DrawSetTextCol(WHITE if self._hover else TEXT, c4d.COLOR_TRANS)
        self.DrawText(self._label, self.BOX + self.GAP, height // 2, c4d.DRAWTEXT_VALIGN_CENTER)

    def InputEvent(self, msg):
        if not _is_left_click(msg):
            return False
        self._checked = not self._checked
        self.Redraw()
        if self.on_change:
            self.on_change()
        return True


class LogView(_HoverArea):
    """The run log in a dark box: wrapped lines, the newest at the bottom, with its scrollbar and clear button inside.

    New lines scroll to the bottom unless the log has been scrolled up to read older ones; scrolling back to the bottom
    follows new lines again. The clear button sits in the bottom-right corner and the newest row wraps before it.
    A right-click offers copying the whole log.
    """

    PAD, LINE_GAP, BAR_W, BAR_INSET, WHEEL_LINES, MIN_LINES = 6, 1, 5, 4, 3, 4
    # The clear button stays CLEAR_MARGIN clear of the bottom edge and of the scrollbar. It is a row plus 2 px tall with
    # its top level with the newest row, so the padding under the text is CLEAR_MARGIN + 2.
    CLEAR_MARGIN = 8
    BOTTOM = CLEAR_MARGIN + 2
    CLEAR_LABEL = "清空"
    CLEAR_TIP = "清空执行日志（在日志上点右键可以复制全部日志）"
    MENU_COPY, MENU_CLEAR = c4d.FIRST_POPUP_ID, c4d.FIRST_POPUP_ID + 1

    def __init__(self):
        super().__init__()
        self._lines = []
        self._rows = []
        self._rows_width = None
        self._wrapped = {}
        self._wrapped_width = None
        self._offset = 0
        self._follow = True
        self._pressed = False
        self._char_widths = {}
        self.on_clear = None

    def set_lines(self, lines):
        self._lines = list(lines)
        self._rows_width = None
        self.Redraw()

    def GetMinSize(self):
        return 120, self.PAD + self.BOTTOM + self.MIN_LINES * self._line_height()

    def _line_height(self):
        return self.DrawGetFontHeight() + self.LINE_GAP

    def _text_right(self):
        """Where the text ends, just left of the scrollbar."""
        return self.GetWidth() - self.BAR_INSET - self.BAR_W - 4

    def _clear_rect(self):
        """The clear button in the bottom-right corner, level with the newest row."""
        width = self.DrawGetTextWidth(self.CLEAR_LABEL) + 2 * ButtonBar.PAD_X
        right = self.GetWidth() - self.BAR_INSET - self.BAR_W - self.CLEAR_MARGIN - 1
        top = self.GetHeight() - self.BOTTOM - self._line_height()
        return right - width + 1, top, right, top + self._line_height() + 1

    def _track(self):
        """The scrollbar runs from the top down to the bottom of the clear button."""
        return self.BAR_INSET, self._clear_rect()[3] + 1

    def _content_height(self):
        return self.PAD + self.BOTTOM + len(self._rows) * self._line_height()

    def _max_offset(self):
        return max(0, self._content_height() - self.GetHeight())

    def _thumb(self):
        top, bottom = self._track()
        return layout.scroll_thumb(self.GetHeight(), self._content_height(), self._offset, bottom - top)

    def _char_width(self, char):
        width = self._char_widths.get(char)
        if width is None:
            width = self._char_widths[char] = self.DrawGetTextWidth(char)
        return width

    def _update_rows(self):
        width = self._text_right() - self.PAD
        if width == self._rows_width:
            return
        # Lines wrapped for this width before are reused, so a new log line only wraps itself.
        known = self._wrapped if width == self._wrapped_width else {}
        wrapped, rows = {}, []
        for line in self._lines:
            line_rows = wrapped.get(line) or known.get(line)
            if line_rows is None:
                line_rows = layout.wrap_text(line, max(1, width), self._char_width)
            wrapped[line] = line_rows
            rows.extend(line_rows)
        if rows:
            # The newest row sits beside the clear button, so it wraps before the button instead of running under it.
            narrow = self._clear_rect()[0] - 4 - self.PAD
            if sum(self._char_width(c) for c in rows[-1]) > narrow:
                rows[-1:] = layout.wrap_text(rows[-1], max(1, narrow), self._char_width)
        self._rows, self._rows_width, self._wrapped, self._wrapped_width = rows, width, wrapped, width
        if self._follow or self._offset >= self._max_offset():
            self._follow, self._offset = True, self._max_offset()
        else:
            self._offset = min(self._offset, self._max_offset())

    def _scroll_to(self, offset):
        self._offset = max(0, min(int(offset), self._max_offset()))
        self._follow = self._offset >= self._max_offset()
        self.Redraw()

    def _part_at(self, x, y):
        left, top, right, bottom = self._clear_rect()
        if left <= x <= right and top <= y <= bottom:
            return "clear"
        track_top, track_bottom = self._track()
        bar_left = self.GetWidth() - self.BAR_INSET - self.BAR_W - 3
        if self._max_offset() > 0 and x >= bar_left and track_top <= y < track_bottom:
            return "bar"
        return None

    def _tooltip(self, part):
        return self.CLEAR_TIP if part == "clear" else ""

    def DrawMsg(self, x1, y1, x2, y2, msg):
        self.OffScreenOn()
        self.SetClippingRegion(x1, y1, x2, y2)
        self._update_rows()
        width, height, line_h, top = self.GetWidth(), self.GetHeight(), self._line_height(), self.PAD
        self.DrawSetPen(BG)
        self.DrawRectangle(0, 0, width, height)
        self.DrawSetTextCol(TEXT, c4d.COLOR_TRANS)
        clear_left, clear_top, clear_right, clear_bottom = self._clear_rect()
        first = max(0, (self._offset - top) // line_h)
        y = top + first * line_h - self._offset
        for row in self._rows[first:]:
            if y >= height:
                break
            if y <= clear_bottom and y + line_h > clear_top:
                # Level with the clear button, as older rows are when scrolled up: end the row before it.
                row = _clip_text(self, row, clear_left - 4 - self.PAD)
            self.DrawText(row, self.PAD, y + line_h // 2, c4d.DRAWTEXT_VALIGN_CENTER)
            y += line_h
        # The padding stays clear, so rows scrolled past the top or bottom do not peek into it.
        self.DrawSetPen(BG)
        self.DrawRectangle(0, 0, width, top - 1)
        self.DrawRectangle(0, height - self.BOTTOM, width, height)
        thumb = self._thumb()
        if thumb is not None:
            track_top, track_bottom = self._track()
            left, right = width - self.BAR_INSET - self.BAR_W, width - self.BAR_INSET - 1
            self.DrawSetPen(CELL_BG)
            self.DrawRoundedRectangle(left, track_top, right, track_bottom - 1, 2, 2)
            start, length = thumb
            self.DrawSetPen(TEXT if self._hover == "bar" else HINT)
            self.DrawRoundedRectangle(left, track_top + start, right, track_top + start + length - 1, 2, 2)
        _paint_button(self, clear_left, clear_top, clear_right, clear_bottom, self.CLEAR_LABEL,
                      hover=self._hover == "clear", pressed=self._pressed)

    def InputEvent(self, msg):
        if msg[c4d.BFM_INPUT_DEVICE] != c4d.BFM_INPUT_MOUSE:
            return False
        channel = msg[c4d.BFM_INPUT_CHANNEL]
        self._update_rows()
        if channel == c4d.BFM_INPUT_MOUSEWHEEL:
            notches = (msg[c4d.BFM_INPUT_VALUE] or 0) / 120.0
            self._scroll_to(self._offset - notches * self.WHEEL_LINES * self._line_height())
            return True
        if channel == c4d.BFM_INPUT_MOUSERIGHT:
            self._show_menu()
            return True
        if channel != c4d.BFM_INPUT_MOUSELEFT:
            return False
        local = self.Global2Local()
        x, y = msg[c4d.BFM_INPUT_X] + local["x"], msg[c4d.BFM_INPUT_Y] + local["y"]
        part = self._part_at(x, y)
        if part == "clear":
            self._pressed = True
            self.Redraw()
            try:
                if self.on_clear:
                    self.on_clear()
            finally:
                self._pressed = False
                self.Redraw()
        elif part == "bar":
            self._on_scrollbar(msg, y)
        return True

    def _on_scrollbar(self, msg, y):
        thumb = self._thumb()
        if thumb is None:
            return
        track_top, track_bottom = self._track()
        start, length = thumb
        if not track_top + start <= y < track_top + start + length:
            # A click on the track above or below the thumb moves a page that way.
            page = max(self._line_height(), self.GetHeight() - self.PAD - self.BOTTOM)
            self._scroll_to(self._offset + (page if y >= track_top + start + length else -page))
            return
        room = track_bottom - track_top - length
        grabbed, origin = _cursor_on_screen(), self._offset
        if room <= 0 or grabbed is None:
            return
        per_pixel = self._max_offset() / float(room)
        self.MouseDragStart(c4d.KEY_MLEFT, msg[c4d.BFM_INPUT_X], msg[c4d.BFM_INPUT_Y],
                            c4d.MOUSEDRAGFLAGS_DONTHIDEMOUSE | c4d.MOUSEDRAGFLAGS_NOMOVE)
        while True:
            result, _dx, _dy, _channels = self.MouseDrag()
            if result != c4d.MOUSEDRAGRESULT_CONTINUE:
                break
            # The real cursor, so the thumb follows the mouse whatever sign MouseDrag gives its deltas.
            cursor = _cursor_on_screen()
            if cursor is not None:
                self._scroll_to(origin + (cursor[1] - grabbed[1]) * per_pixel)
        self.MouseDragEnd()

    def _show_menu(self):
        menu = c4d.BaseContainer()
        menu.InsData(self.MENU_COPY, "复制全部日志")
        menu.InsData(self.MENU_CLEAR, "清空日志")
        chosen = c4d.gui.ShowPopupDialog(cd=None, bc=menu, x=c4d.MOUSEPOS, y=c4d.MOUSEPOS)
        if chosen == self.MENU_COPY:
            c4d.CopyStringToClipboard("\n".join(self._lines))
        elif chosen == self.MENU_CLEAR and self.on_clear:
            self.on_clear()


class ThumbStrip(c4d.gui.GeUserArea):
    """One row of thumbnails with a send checkbox each; scrolls horizontally with the mouse wheel when it overflows."""

    CELL_W, CELL_H, LABEL_H, PAD, BAR_H = 112, 63, 18, 4, 4
    BOX, BOX_INSET = 16, 4

    def __init__(self):
        super().__init__()
        self._items = []
        self._selected = -1
        self._offset = 0
        self.on_select = None
        self.on_open = None
        self.on_toggle = None

    @classmethod
    def height(cls):
        return cls.CELL_H + cls.LABEL_H + 2 * cls.PAD + cls.BAR_H

    def set_items(self, items, selected):
        """items: [(thumbnail BaseBitmap or None, label, checked)]."""
        self._items = list(items)
        self._selected = selected
        self._reveal(selected)
        self.Redraw()

    def _content_width(self):
        return self.PAD + len(self._items) * (self.CELL_W + self.PAD)

    def _clamp(self):
        self._offset = max(0, min(self._offset, self._content_width() - self.GetWidth()))

    def _reveal(self, index):
        if 0 <= index < len(self._items):
            left = self._left(index)
            width = self.GetWidth()
            if left < self.PAD:
                self._offset -= self.PAD - left
            elif width > 0 and left + self.CELL_W + self.PAD > width:
                self._offset += left + self.CELL_W + self.PAD - width
        self._clamp()

    def GetMinSize(self):
        return 200, self.height()

    def Sized(self, w, h):
        self._clamp()

    def _left(self, index):
        return self.PAD + index * (self.CELL_W + self.PAD) - self._offset

    def DrawMsg(self, x1, y1, x2, y2, msg):
        self.OffScreenOn()
        self.SetClippingRegion(x1, y1, x2, y2)
        self.DrawSetPen(BG)
        self.DrawRectangle(x1, y1, x2, y2)
        if not self._items:
            self.DrawSetTextCol(HINT, c4d.COLOR_TRANS)
            self.DrawText("暂无参考图：用上面的按钮捕捉视图、粘贴或添加图片", self.PAD + 6, self.height() // 2,
                          c4d.DRAWTEXT_VALIGN_CENTER)
            return
        top = self.PAD
        for index, (bmp, label, checked) in enumerate(self._items):
            left = self._left(index)
            if left + self.CELL_W < x1 or left > x2:
                continue
            self.DrawSetPen(CELL_BG)
            self.DrawRectangle(left, top, left + self.CELL_W - 1, top + self.CELL_H - 1)
            if bmp is not None and bmp.GetBw() > 0 and bmp.GetBh() > 0:
                w, h, dx, dy = _fit(bmp.GetBw(), bmp.GetBh(), self.CELL_W, self.CELL_H)
                self.DrawBitmap(bmp, left + dx, top + dy, w, h, 0, 0, bmp.GetBw(), bmp.GetBh(), c4d.BMP_NORMALSCALED)
            _draw_checkbox(self, left + self.BOX_INSET, top + self.BOX_INSET, self.BOX, checked)
            selected = index == self._selected
            if selected:
                self.DrawSetPen(HIGHLIGHT)
                self.DrawRectangle(left, top + self.CELL_H, left + self.CELL_W - 1, top + self.CELL_H + self.LABEL_H - 1)
                for inset in (0, 1):
                    self.DrawFrame(left + inset, top + inset, left + self.CELL_W - 1 - inset,
                                   top + self.CELL_H + self.LABEL_H - 1 - inset)
            self.DrawSetTextCol(c4d.Vector(1) if selected else TEXT if checked else HINT, c4d.COLOR_TRANS)
            self.DrawText(_clip_text(self, label, self.CELL_W - 6), left + 3, top + self.CELL_H + self.LABEL_H // 2,
                          c4d.DRAWTEXT_VALIGN_CENTER)
        content, width = self._content_width(), self.GetWidth()
        if content > width > 0:
            bar_y = self.height() - self.BAR_H
            self.DrawSetPen(CELL_BG)
            self.DrawRectangle(0, bar_y, width, bar_y + self.BAR_H - 1)
            start = int(width * self._offset / float(content))
            length = max(20, int(width * width / float(content)))
            self.DrawSetPen(HINT)
            self.DrawRectangle(start, bar_y, min(width, start + length), bar_y + self.BAR_H - 1)

    def _hit(self, x, y):
        if not self.PAD <= y <= self.PAD + self.CELL_H + self.LABEL_H:
            return None
        for index in range(len(self._items)):
            left = self._left(index)
            if left <= x < left + self.CELL_W:
                return index
        return None

    def _on_checkbox(self, index, x, y):
        # A few pixels of slack around the box, so it is easy to hit.
        left, top = self._left(index) + self.BOX_INSET, self.PAD + self.BOX_INSET
        return left - 3 <= x <= left + self.BOX + 3 and top - 3 <= y <= top + self.BOX + 3

    def InputEvent(self, msg):
        if msg[c4d.BFM_INPUT_DEVICE] == c4d.BFM_INPUT_MOUSE and msg[c4d.BFM_INPUT_CHANNEL] == c4d.BFM_INPUT_MOUSEWHEEL:
            self._offset -= int(msg[c4d.BFM_INPUT_VALUE] or 0)
            self._clamp()
            self.Redraw()
            return True
        if not _is_left_click(msg):
            return False
        local = self.Global2Local()
        x, y = msg[c4d.BFM_INPUT_X] + local["x"], msg[c4d.BFM_INPUT_Y] + local["y"]
        index = self._hit(x, y)
        if index is None:
            return True
        if self._on_checkbox(index, x, y):
            if self.on_toggle:
                self.on_toggle(index)
        elif msg[c4d.BFM_INPUT_DOUBLECLICK]:
            if self.on_open:
                self.on_open(index)
        else:
            self._selected = index
            self.Redraw()
            if self.on_select:
                self.on_select(index)
        return True


class ImageView(c4d.gui.GeUserArea):
    """The result preview, with its caption in a band along the bottom edge."""

    def __init__(self, hint):
        super().__init__()
        self._bmp = None
        self._caption = ""
        self._hint = hint
        self.on_open = None

    def set_bitmap(self, bmp, caption=""):
        self._bmp = bmp
        self._caption = caption
        self.Redraw()

    def GetMinSize(self):
        return 240, 120

    def DrawMsg(self, x1, y1, x2, y2, msg):
        self.OffScreenOn()
        self.SetClippingRegion(x1, y1, x2, y2)
        width, height = self.GetWidth(), self.GetHeight()
        self.DrawSetPen(BG)
        self.DrawRectangle(0, 0, width, height)
        bmp = self._bmp
        if bmp is None or bmp.GetBw() <= 0 or bmp.GetBh() <= 0:
            self.DrawSetTextCol(HINT, c4d.COLOR_TRANS)
            self.DrawText(self._hint, width // 2, height // 2, CENTERED)
            return
        band = self.DrawGetFontHeight() + 8 if self._caption else 0
        image_h = height - band
        w, h, dx, dy = _fit(bmp.GetBw(), bmp.GetBh(), width - 8, image_h - 8)
        self.DrawBitmap(bmp, 4 + dx, 4 + dy, w, h, 0, 0, bmp.GetBw(), bmp.GetBh(), c4d.BMP_NORMALSCALED)
        if band:
            self.DrawSetPen(CELL_BG)
            self.DrawRectangle(0, image_h, width, height)
            self.DrawSetTextCol(TEXT, c4d.COLOR_TRANS)
            self.DrawText(_clip_text(self, self._caption, width - 16), 8, image_h + band // 2,
                          c4d.DRAWTEXT_VALIGN_CENTER)

    def InputEvent(self, msg):
        if _is_left_click(msg) and msg[c4d.BFM_INPUT_DOUBLECLICK] and self.on_open:
            self.on_open()
        return True
