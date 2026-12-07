"""Walk both sewn edges from the corresponding start ends.

A pairing side may be a chain of up to three connected ring edges.  The
chain is measured continuously from the side's sewing start, accumulating
millimetres through every corner; the reversed side is walked from its own
start at the opposite end of the chain in the correct sewing order.
"""

from bisect import bisect_right
from dataclasses import dataclass

from seamgrade.grading import GradedPiece, Trace
from seamgrade.model import Match, Side


# Two marks resolving to the same chain junction within this many mm are the
# same junction mark and are counted once.
JUNCTION_EPS = 1e-6


@dataclass(frozen=True)
class Chain:
    """Ordered connected edge traces of one side in ring-authored direction."""

    side: Side
    traces: tuple[Trace, ...]
    offsets: tuple[float, ...]
    boundaries: tuple[float, ...]

    @classmethod
    def build(cls, piece: GradedPiece, side: Side) -> "Chain":
        traces = tuple(piece.traces[edge_id] for edge_id in side.edges)
        offsets: list[float] = []
        total = 0.0
        for trace in traces:
            offsets.append(total)
            total += trace.length
        return cls(side, traces, tuple(offsets), (*offsets, total))

    @property
    def length(self) -> float:
        """Continuous mm along the whole chain in authored ring order."""
        return self.boundaries[-1]

    def edge_index_at(self, authored_distance: float) -> int:
        distance = min(max(authored_distance, 0.0), self.length)
        index = bisect_right(self.boundaries, distance) - 1
        return min(index, len(self.traces) - 1)

    def at_authored(self, distance: float) -> tuple[tuple[float, float], tuple[float, float]]:
        """Point and authored tangent at ``distance`` along ring order."""
        distance = min(max(distance, 0.0), self.length)
        # Snap to shared corners so a reverse walk whose arithmetic rounds
        # across a junction still lands exactly on the corner vertex.
        for boundary in self.boundaries:
            if abs(distance - boundary) <= 1e-9:
                distance = boundary
                break
        index = self.edge_index_at(distance)
        return self.traces[index].at(distance - self.offsets[index])

    def at_sewn(self, distance: float, reverse: bool = False):
        """Point and sewing-direction tangent at mm from this side's start.

        For a forward side the start is the first edge's authored start; for a
        reversed side it is the last edge's authored end, so the chain is
        traversed backwards through the corners in sewing order.
        """
        authored = self.length - distance if reverse else distance
        point, tangent = self.at_authored(authored)
        return point, (-tangent[0], -tangent[1]) if reverse else tangent


@dataclass(frozen=True)
class ChainMark:
    """A named notch located on a chained side at a sewing-order distance."""

    name: str
    distance: float
    edge: str
    junction: bool


def chain_marks(piece: GradedPiece, side: Side, reverse: bool = False) -> tuple[ChainMark, ...]:
    """Return the side's named marks in sewing order.

    Distances accumulate across the chained edges from the sewing start.  A
    notch at a shared junction is one physical mark of the chain: identical
    name records landing on the same junction (for example an end fraction on
    one edge and a start fraction on its neighbour) are collapsed to one.
    """
    chain = Chain.build(piece, side)
    raw: list[ChainMark] = []
    for notch in piece.piece.notches:
        if notch.edge not in side.edges:
            continue
        index = side.edges.index(notch.edge)
        authored = chain.offsets[index] + notch.fraction * chain.traces[index].length
        sewn = chain.length - authored if reverse else authored
        at_junction = any(abs(authored - boundary) <= JUNCTION_EPS
                          for boundary in chain.boundaries)
        raw.append(ChainMark(notch.name, sewn, notch.edge, at_junction))
    ordered = sorted(raw, key=lambda mark: (mark.distance, mark.name))
    kept: list[ChainMark] = []
    for mark in ordered:
        if (kept and kept[-1].name == mark.name
                and abs(kept[-1].distance - mark.distance) <= JUNCTION_EPS):
            # Same named mark reached through both edges at one junction.
            continue
        kept.append(mark)
    return tuple(kept)


def notch_distances(piece: GradedPiece, side: Side, reverse=False) -> dict[str, float]:
    """Map each notch name to its cumulative mm from the side's sewing start."""
    return {mark.name: mark.distance for mark in chain_marks(piece, side, reverse)}


@dataclass(frozen=True)
class Station:
    name: str
    left: float | None
    right: float | None

    @property
    def difference(self):
        if self.left is None or self.right is None:
            return None
        return self.right - self.left


@dataclass(frozen=True)
class Walk:
    match: Match
    left_length: float
    right_length: float
    stations: tuple[Station, ...]

    @property
    def difference(self):
        return self.right_length - self.left_length

    @property
    def fits(self):
        limit = self.match.tolerance + 1e-8
        return (min(self.left_length, self.right_length) > 0
                and abs(self.difference) <= limit
                and all(row.difference is not None and abs(row.difference) <= limit
                        for row in self.stations))


def compare(match: Match, pieces: dict[str, GradedPiece]) -> Walk:
    left, right = pieces[match.left.piece], pieces[match.right.piece]
    a = notch_distances(left, match.left)
    b = notch_distances(right, match.right, match.reverse)
    ordered = sorted(a.keys() | b.keys(), key=lambda key: (a.get(key, b.get(key)), key))
    return Walk(match, Chain.build(left, match.left).length,
                Chain.build(right, match.right).length,
                tuple(Station(name, a.get(name), b.get(name)) for name in ordered))


def walk_positions(match: Match, pieces: dict[str, GradedPiece], distance: float) -> tuple[tuple[float, float], tuple[float, float]]:
    """Paired cursor points at the same sewn distance from each start end."""
    left_chain = Chain.build(pieces[match.left.piece], match.left)
    right_chain = Chain.build(pieces[match.right.piece], match.right)
    return (left_chain.at_sewn(distance, False)[0],
            right_chain.at_sewn(distance, match.reverse)[0])


def chain_points(piece: GradedPiece, side: Side, reverse: bool = False) -> tuple[tuple[float, float], ...]:
    """Full chain polyline in sewing order for canvas/SVG highlighting."""
    chain = Chain.build(piece, side)
    authored: list[tuple[float, float]] = []
    for trace in chain.traces:
        authored.extend(trace.points if not authored else trace.points[1:])
    return tuple(reversed(authored)) if reverse else tuple(authored)
