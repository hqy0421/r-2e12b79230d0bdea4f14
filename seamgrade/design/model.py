"""Versioned project documents and source edits. All coordinates use millimetres."""

from dataclasses import dataclass, replace
import json
from pathlib import Path
import tempfile

Point = tuple[float, float]


@dataclass(frozen=True)
class Edge:
    id: str
    start: str
    end: str
    control: str | None = None


@dataclass(frozen=True)
class Notch:
    name: str
    edge: str
    fraction: float


@dataclass(frozen=True)
class Piece:
    id: str
    name: str
    points: dict[str, Point]
    edges: tuple[Edge, ...]
    notches: tuple[Notch, ...]
    allowance: float


MAX_SIDE_EDGES = 3


@dataclass(frozen=True, init=False)
class Side:
    """One side of a seam pairing: one edge or a chain of connected edges.

    ``edges`` holds the selected edge ids in the piece ring's authored
    direction (each edge runs from its ``start`` point to its ``end`` point);
    ``edge`` is the first/anchor edge and mirrors ``edges[0]``.  A chain may
    contain at most :data:`MAX_SIDE_EDGES` edges that form one continuous arc
    of the closed edge ring; :func:`canonical_side` verifies that and rotates
    the selection into ring order.  The pairing's ``reverse`` flag then
    decides whether the second side is sewn from the opposite end of its
    chain.

    Construction accepts the historical single-edge form ``Side(piece,
    edge_id)`` as well as ``Side(piece, (edge_id, ...))`` and the keyword
    forms ``edge=``, ``edges=`` (plus ``chain=`` / ``edge_ids=`` aliases).
    Every form normalizes to the same immutable value, so equal chains compare
    equal regardless of how they were built.
    """

    piece: str
    edges: tuple[str, ...]

    def __init__(self, piece: str, edges=None, *, edge=None,
                 chain=None, edge_ids=None):
        spec = next((value for value in (edges, chain, edge_ids)
                     if value is not None), None)
        if spec is None:
            spec = edge
        if spec is None:
            raise ValueError("A side needs an edge or a chain of edges")
        chain_edges = (spec,) if isinstance(spec, str) else tuple(spec)
        chain_edges = tuple(label(item) for item in chain_edges)
        object.__setattr__(self, "piece", label(piece))
        object.__setattr__(self, "edges", chain_edges)

    @property
    def edge(self) -> str:
        """The first edge of the chain (the only edge for legacy sides)."""
        return self.edges[0]

    @property
    def chain(self) -> tuple[str, ...]:
        """Alias for the ordered edge chain."""
        return self.edges


@dataclass(frozen=True)
class Match:
    id: str
    name: str
    left: Side
    right: Side
    reverse: bool
    tolerance: float


@dataclass(frozen=True)
class Project:
    name: str
    base: str
    sizes: tuple[str, ...]
    pieces: dict[str, Piece]
    deltas: dict[str, dict[str, dict[str, Point]]]
    matches: tuple[Match, ...]

    def offset(self, size: str, piece: str, point: str) -> Point:
        if size not in self.sizes:
            raise ValueError(f"Unknown size {size!r}")
        return self.deltas.get(size, {}).get(piece, {}).get(point, (0.0, 0.0))

    def edit_point(self, size: str, piece: str, point: str, value: Point) -> "Project":
        original = self.pieces[piece]
        if point not in original.points or size not in self.sizes:
            raise ValueError("Select an existing point and size")
        value = vector(value, "point")
        if size == self.base:
            updated = replace(original, points={**original.points, point: value})
            return replace(self, pieces={**self.pieces, piece: updated})
        layer = self.deltas.get(size, {})
        points = layer.get(piece, {})
        return replace(self, deltas={**self.deltas, size: {
            **layer, piece: {**points, point: value}
        }})

    def edit_match(self, entry: Match) -> "Project":
        # Validation and chain canonicalization happen before the stored
        # match tuple is touched, so a rejected change leaves the original
        # pairing exactly as it was.  Existing ids keep their list position;
        # a genuinely new pairing is appended.
        entry = validate_match(entry, self.pieces)
        if any(row.id == entry.id for row in self.matches):
            rows = tuple(entry if row.id == entry.id else row for row in self.matches)
        else:
            rows = (*self.matches, entry)
        return replace(self, matches=rows)


def number(value, label, low=-1_000_000, high=1_000_000):
    if type(value) not in (float, int) or not low <= value <= high:
        raise ValueError(f"Invalid {label}: expected finite value in [{low}, {high}]")
    return float(value)


def vector(value, label):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"Invalid {label}: expected an x/y pair")
    return tuple(number(component, label) for component in value)


def label(value):
    if not isinstance(value, str) or not value.strip() or any(
        not (code in (9, 10, 13) or 32 <= code <= 0xD7FF
             or 0xE000 <= code <= 0xFFFD or 0x10000 <= code <= 0x10FFFF)
        for code in map(ord, value)
    ):
        raise ValueError("Expected a nonempty text label")
    return value.strip()


def unique(items):
    if len(set(items)) != len(items):
        raise ValueError("Repeated identifier")
    return items


def read_piece(raw):
    points = {label(key): vector(value, "coordinate") for key, value in raw["points"].items()}
    edges = tuple(Edge(label(item["id"]), label(item["start"]), label(item["end"]),
                       label(item["control"]) if "control" in item else None)
                  for item in raw["edges"])
    edge_ids = set(unique([edge.id for edge in edges]))
    if len(edges) < 3:
        raise ValueError("A piece needs at least three edges")
    for index, edge in enumerate(edges):
        if edge.start == edge.end or edge.end != edges[(index + 1) % len(edges)].start:
            raise ValueError("Piece edges must be a directed closed ring")
        if edge.start not in points or edge.end not in points or (
            edge.control and edge.control not in points
        ):
            raise ValueError("An edge refers to an unknown point")
    notches = tuple(Notch(label(item["name"]), label(item["edge"]),
                          number(item["fraction"], "notch fraction", 0.0, 1.0))
                     for item in raw.get("notches", []))
    unique([(item.edge, item.name) for item in notches])
    if any(n.edge not in edge_ids for n in notches):
        raise ValueError("A notch refers to an unknown edge")
    return Piece(label(raw["id"]), label(raw["name"]), points, edges, notches,
                 number(raw["allowance"], "allowance", 0, 60))


def canonical_side(side: Side, pieces: dict[str, Piece]) -> Side:
    """Validate a side against its piece ring and return ring-ordered edges.

    The selection must name one to :data:`MAX_SIDE_EDGES` distinct edges of
    the same piece that form a single directed contiguous arc of the closed
    ring (``edge[i].end == edge[i + 1].start``, including the wrap from the
    last ring edge back to the first).  The returned :class:`Side` is rotated
    into that authored sewing order so length accumulation always crosses the
    corners continuously.
    """
    piece = pieces.get(side.piece)
    if piece is None:
        raise ValueError(f"Unknown match side {side.piece}/{side.edge}")
    by_id = {edge.id: edge for edge in piece.edges}
    missing = next((edge_id for edge_id in side.edges if edge_id not in by_id), None)
    if missing is not None:
        raise ValueError(f"Unknown match side {side.piece}/{missing}")
    if len(side.edges) > MAX_SIDE_EDGES:
        raise ValueError(
            f"A side may chain at most {MAX_SIDE_EDGES} connected edges")
    ring_next = {
        edge.id: piece.edges[(index + 1) % len(piece.edges)].id
        for index, edge in enumerate(piece.edges)
    }
    # Candidate arc starts in the piece's authored ring-list order.  A proper
    # arc has exactly one start whose k-step walk is the whole selection; a
    # full ring selection accepts its natural first edge.
    starts = [edge.id for edge in piece.edges if edge.id in set(side.edges)]
    wanted = set(side.edges)
    for start in starts:
        order, current = [], start
        for _ in range(len(side.edges)):
            order.append(current)
            current = ring_next[current]
        if len(set(order)) == len(order) and set(order) == wanted:
            return Side(side.piece, tuple(order))
    joined = ", ".join(side.edges)
    raise ValueError(
        f"Edges {joined} on {side.piece} are not one connected chain: "
        "select consecutive edges around the piece ring")


def validate_match(entry: Match, pieces: dict[str, Piece]) -> Match:
    if entry.left.piece == entry.right.piece:
        raise ValueError("Choose edges on different pieces")
    left = canonical_side(entry.left, pieces)
    right = canonical_side(entry.right, pieces)
    if type(entry.reverse) is not bool:
        raise ValueError("Match direction must be a boolean")
    number(entry.tolerance, "tolerance", 0, 100)
    return replace(entry, left=left, right=right)


def read_side(raw) -> Side:
    """Decode a side row: legacy ``[piece, edge]`` or chained
    ``[piece, [edge, ...]]`` (plus object forms for forward compatibility)."""
    if isinstance(raw, dict):
        piece = raw.get("piece")
        if "edges" in raw:
            edges = raw["edges"]
        elif "edge" in raw:
            edges = raw["edge"]
        else:
            raise ValueError("Invalid match side")
        return Side(label(piece), edges)
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        raise ValueError("Invalid match side")
    piece = label(raw[0])
    spec = raw[1]
    if isinstance(spec, str):
        return Side(piece, spec)
    if isinstance(spec, (list, tuple)) and spec and all(
        isinstance(item, str) for item in spec
    ):
        return Side(piece, tuple(spec))
    raise ValueError("Invalid match side edges")


def decode(raw):
    if type(raw["version"]) is not int or raw["version"] not in (1, 2):
        raise ValueError("Unsupported SeamGrade document version")
    sizes = tuple(unique([label(size) for size in raw["sizes"]]))
    base = label(raw["base"])
    if base not in sizes:
        raise ValueError("Base size must exist")
    items = [read_piece(item) for item in raw["pieces"]]
    unique([item.id for item in items])
    pieces = {item.id: item for item in items}
    if not pieces:
        raise ValueError("Project must contain at least one piece")
    deltas = {}
    for size, layer in raw.get("deltas", {}).items():
        if size not in sizes or size == base:
            raise ValueError("Deltas must refer to a non-base size")
        deltas[size] = {}
        for key, points in layer.items():
            if key not in pieces or not points.keys() <= pieces[key].points.keys():
                raise ValueError("Delta refers to an unknown piece or point")
            deltas[size][key] = {k: vector(v, "delta") for k, v in points.items()}
    raw_matches = tuple(
        Match(label(row["id"]), label(row["name"]),
              read_side(row["left"]), read_side(row["right"]),
              row["reverse"], row["tolerance"]) for row in raw.get("matches", [])
    )
    unique([item.id for item in raw_matches])
    matches = tuple(validate_match(item, pieces) for item in raw_matches)
    return Project(label(raw["name"]), base, sizes, pieces, deltas, matches)


def load(path: Path) -> Project:
    try:
        return decode(json.loads(path.read_text(encoding="utf-8")))
    except (KeyError, AttributeError, TypeError, OverflowError) as exc:
        raise ValueError("Malformed SeamGrade project") from exc


def encode(project: Project):
    pieces = []
    for piece in project.pieces.values():
        edges = []
        for edge in piece.edges:
            row = {"id": edge.id, "start": edge.start, "end": edge.end}
            if edge.control is not None:
                row["control"] = edge.control
            edges.append(row)
        pieces.append({"id": piece.id, "name": piece.name, "points": piece.points,
                       "allowance": piece.allowance, "edges": edges,
                       "notches": [vars(item) for item in piece.notches]})
    def side_row(side):
        # Keep the legacy two-element form for a single edge so ordinary
        # projects stay byte-shaped-compatible; chains use an edge-id list.
        if len(side.edges) == 1:
            return [side.piece, side.edges[0]]
        return [side.piece, list(side.edges)]

    matches = [dict(id=row.id, name=row.name, left=side_row(row.left),
                    right=side_row(row.right), reverse=row.reverse,
                    tolerance=row.tolerance) for row in project.matches]
    return dict(version=1, name=project.name, base=project.base, sizes=project.sizes,
                pieces=pieces, deltas=project.deltas, matches=matches)


def write_text(path: Path, content: str):
    """Finish writing beside the destination before replacing it."""
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                     dir=path.parent, delete=False) as stream:
        staged = Path(stream.name)
        try:
            stream.write(content)
            stream.flush()
            stream.close()
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)


def save(project: Project, path: Path):
    write_text(path, json.dumps(encode(project), ensure_ascii=False, indent=2, allow_nan=False) + "\n")
