"""Layout arithmetic for the panel's custom-drawn widgets; pure Python, so it can be tested outside Cinema 4D."""


def share_width(natural, growing, spare):
    """Widths for a row of buttons: the growing ones even out first, then share what is left; others stay natural.

    `natural` are the widths the labels need, `growing` the indices that may get wider and `spare` the extra pixels.
    """
    widths = list(natural)
    if spare <= 0 or not growing:
        return widths
    budget = sum(natural[i] for i in growing) + spare
    remaining = sorted(growing, key=lambda i: natural[i], reverse=True)
    while remaining:
        level = budget // len(remaining)
        if natural[remaining[0]] > level:
            budget -= natural[remaining[0]]
            remaining.pop(0)
            continue
        for i in remaining:
            widths[i] = level
        # Whatever does not divide evenly goes one pixel each to the rightmost of them, so none stands out.
        extra = budget - level * len(remaining)
        for i in sorted(remaining)[len(remaining) - extra:]:
            widths[i] += 1
        break
    return widths


# A row should not start with closing punctuation or end with opening punctuation.
CLOSING = set("，。、；：！？）》」』】”’,.;:!?)]}")
OPENING = set("（《「『【“‘([{")


def _is_wide(char):
    return ord(char) >= 0x2E80


def _can_break(before, after):
    """Whether a row may end between these two characters."""
    if after in CLOSING or before in OPENING:
        return False
    return before == " " or after == " " or _is_wide(before) or _is_wide(after)


def wrap_text(text, width, char_width):
    """Split one line into rows no wider than `width`, measuring each character with `char_width`.

    Rows break at spaces and between Chinese characters; a word too long for a row breaks anywhere. Spaces at the
    edges of a row are dropped, and punctuation stays with the character before it.
    """
    rows, start, used, last_break, i = [], 0, 0, None, 0
    while i < len(text):
        w = char_width(text[i])
        if used + w > width and i > start:
            cut = last_break
            if cut is None:
                cut = i
                if text[cut] in CLOSING and cut - 1 > start:
                    cut -= 1
            rows.append(text[start:cut].rstrip(" "))
            start = cut
            while start < len(text) and text[start] == " ":
                start += 1
            i = max(i, start)
            used = sum(char_width(c) for c in text[start:i])
            last_break = None
            continue
        used += w
        i += 1
        if i < len(text) and _can_break(text[i - 1], text[i]):
            last_break = i
    if start < len(text):
        rows.append(text[start:].rstrip(" "))
    return rows or [""]


def scroll_thumb(view, content, offset, track, minimum=16):
    """(start, length) of a scrollbar thumb along a track `track` pixels long, or None when the content fits.

    `view` is how much is visible, `content` how much there is and `offset` how far it is scrolled.
    """
    if content <= view or track <= 0:
        return None
    length = max(min(minimum, track), track * view // content)
    room = content - view
    return (track - length) * min(max(offset, 0), room) // room, length
