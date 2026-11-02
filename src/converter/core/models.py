from dataclasses import dataclass, field
from typing import Any, Final

ITEM_NODE: Final[dict[str, Any]] = {"item": True}
_ITEM_DICT = ITEM_NODE


@dataclass(slots=True)
class Node:
    """Represents a node within the hierarchical tree structure."""

    children: dict[str, "Node"] = field(default_factory=dict)
    is_item: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Convert the Node hierarchy into a JSON-serializable dictionary.

        Returns:
            dict[str, Any]: Dictionary representation of the current node.
        """
        if self.is_item:
            return ITEM_NODE

        return {
            "children": {
                key: child.to_dict()
                for key, child in self.children.items()
            }
        }
