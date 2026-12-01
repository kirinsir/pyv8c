"""The minimum Range surface CreepJS and ``document.createRange()`` actually call.

Geometry is the element's existing border box. This module does not build line
boxes, and the other Range mutators stay stubs.
"""
from pyv8c import pyv8

from ...idl import interface
from ...foundation.arguments import MISSING, interface_value, missing_error
from ..page_errors import dom_exception
from .nodes import Node
from .rect import DOMRect, DOMRectList
from .utils import is_element


def _invalid_node(detail):
    raise dom_exception(
        "InvalidNodeTypeError",
        f"Failed to execute 'selectNode' on 'Range': {detail}",
    )


@interface("AbstractRange", None)
class AbstractRange:
    """Boundary storage shared with the StaticRange stub.

    The stub constructor does not call this, so every getter tolerates a missing
    boundary and returns null rather than raising.
    """

    def __init__(self, *_extra, document=None, **_):
        self._document = document
        self._start_node = document
        self._start_offset = 0
        self._end_node = document
        self._end_offset = 0

    def _node(self, edge):
        return getattr(self, f"_{edge}_node", None)

    def _offset(self, edge):
        return getattr(self, f"_{edge}_offset", 0)

    def _place(self, start_node, start_offset, end_node, end_offset):
        self._start_node = start_node
        self._start_offset = start_offset
        self._end_node = end_node
        self._end_offset = end_offset

    def get_startContainer(self):
        node = self._node("start")
        return node if node is not None else pyv8.Null

    def get_endContainer(self):
        node = self._node("end")
        return node if node is not None else pyv8.Null

    def get_startOffset(self):
        return self._offset("start")

    def get_endOffset(self):
        return self._offset("end")

    def get_collapsed(self):
        return (self._node("start") is self._node("end")
                and self._offset("start") == self._offset("end"))


@interface("NodeRange", "AbstractRange")
class NodeRange(AbstractRange):
    """The IDL parent between AbstractRange and Range. It adds no behaviour."""


@interface("Range", "NodeRange")
class Range(NodeRange):
    def __init__(self, *_extra, _realm=None, document=None, **_):
        if document is None and _realm is not None:
            document = getattr(_realm, "document", None)
        super().__init__(document=document)

    def fn_selectNode(self, node=MISSING, *_extra):
        if node is MISSING:
            raise missing_error("Range", "selectNode", 1, 0, constructor=False)
        node = interface_value(node, "Node", "Range", "selectNode", 1)
        if getattr(node, "nodeType", None) == Node.DOCUMENT_TYPE_NODE:
            _invalid_node("the given Node is a DocumentType Node.")
        parent = getattr(node, "parentNode", None)
        if parent is None:
            _invalid_node("the given Node has no parent.")
        try:
            index = parent._children.index(node)
        except (AttributeError, ValueError):
            _invalid_node("the given Node has no parent.")
        self._place(parent, index, parent, index + 1)

    def _selected_children(self):
        start = self._node("start")
        if start is None or start is not self._node("end"):
            return ()
        children = getattr(start, "_children", None)
        if children is None:
            return ()
        begin = self._offset("start")
        finish = self._offset("end")
        if finish < begin:
            begin, finish = finish, begin
        count = len(children)
        begin = max(0, begin)
        finish = min(count, finish)
        return tuple(children[index] for index in range(begin, finish))

    def fn_getClientRects(self, *_extra):
        rects = []
        for node in self._selected_children():
            if not is_element(node):
                continue
            rects.extend(node.fn_getClientRects()._items())
        return DOMRectList(values=tuple(rects))

    def fn_getBoundingClientRect(self, *_extra):
        rects = self.fn_getClientRects()._items()
        if not rects:
            return DOMRect(0, 0, 0, 0)
        left = min(rect.get_left() for rect in rects)
        top = min(rect.get_top() for rect in rects)
        right = max(rect.get_right() for rect in rects)
        bottom = max(rect.get_bottom() for rect in rects)
        return DOMRect(left, top, right - left, bottom - top)

    def get_commonAncestorContainer(self):
        start = self._node("start")
        end = self._node("end")
        if start is None or end is None:
            return pyv8.Null
        if start is end:
            return start
        seen = set()
        node = end
        while node is not None:
            seen.add(id(node))
            node = getattr(node, "parentNode", None)
        node = start
        while node is not None:
            if id(node) in seen:
                return node
            node = getattr(node, "parentNode", None)
        return pyv8.Null
