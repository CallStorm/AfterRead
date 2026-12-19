def note_assets(text: str, ready: list[str]) -> tuple[str, ...]:
    if not text.strip() and not ready:
        raise ValueError("EMPTY_NOTE")
    return tuple(dict.fromkeys(ready))


def document_text(doc, assets):
    """Validate the editor tree, preserving inline text and block boundaries."""
    blocks = {"paragraph", "heading", "blockquote", "bulletList", "orderedList", "image"}
    inline = {"text", "hardBreak"}
    images = {}

    def require(ok):
        if not ok:
            raise ValueError("INVALID_DOCUMENT")

    def visit(node, allowed, depth):
        require(depth <= 32 and isinstance(node, dict))
        kind = node.get("type")
        require(isinstance(kind, str) and kind in allowed)
        if kind == "text":
            require(node.keys() <= {"type", "text", "marks"})
            text = node.get("text")
            require(isinstance(text, str) and text and "\0" not in text)
            marks = node.get("marks", [])
            require(
                isinstance(marks, list)
                and all(mark in ({"type": "bold"}, {"type": "italic"}) for mark in marks)
            )
            return text
        if kind == "hardBreak":
            require(len(node) == 1)
            return "\n"
        if kind == "image":
            require(node.keys() == {"type", "attrs"})
            attrs = node["attrs"]
            require(isinstance(attrs, dict) and attrs.keys() == {"asset_id"})
            asset = attrs["asset_id"]
            require(isinstance(asset, str) and asset in assets and asset not in images)
            images[asset] = None
            return ""
        fields = {"type", "content"}
        if kind in ("heading", "orderedList"):
            fields.add("attrs")
            attrs = node.get("attrs", {})
            require(isinstance(attrs, dict))
            if kind == "heading":
                require(
                    attrs.keys() == {"level"}
                    and type(attrs["level"]) is int
                    and 1 <= attrs["level"] <= 3
                )
            else:
                start = attrs.get("start", 1)
                require(
                    attrs.keys() <= {"start", "type"}
                    and attrs.get("type") is None
                    and type(start) is int
                    and 1 <= start <= 2147483647
                )
        require(node.keys() <= fields)
        children = node.get("content", [])
        line = kind in ("paragraph", "heading")
        require(isinstance(children, list) and (line or children))
        if kind == "listItem":
            require(isinstance(children[0], dict) and children[0].get("type") == "paragraph")
        child_types = inline if line else blocks
        if kind in ("bulletList", "orderedList"):
            child_types = {"listItem"}
        return ("" if line else "\n").join(
            visit(child, child_types, depth + 1) for child in children
        )

    text = visit(doc, {"doc"}, 0).strip()
    require(not images or list(images) == assets)
    return text
