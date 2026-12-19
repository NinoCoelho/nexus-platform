# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""TypedDict types for vault_graph."""

from __future__ import annotations

from typing import NotRequired, TypedDict


class GraphNode(TypedDict):
    path: str
    size: int
    folder: str
    tags: list[str]
    title: str
    degree: NotRequired[int]


class GraphEdge(TypedDict):
    from_: str
    to: str


class ScopedGraphEdge(TypedDict):
    from_: str
    to: str
    type: str


class EntityNode(TypedDict):
    id: int
    name: str
    type: str
    source_paths: list[str]


class GraphData(TypedDict):
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    orphans: list[str]


class ScopedGraphData(TypedDict):
    nodes: list[GraphNode]
    edges: list[ScopedGraphEdge]
    entity_nodes: list[EntityNode]
    orphans: list[str]
