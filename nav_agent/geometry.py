"""Continuous Euclidean distance for segments and axis-aligned boxes."""

import math

from .domain import Box, Point


def _axis_gap(coordinate: float, lower: float, upper: float) -> float:
    return max(lower - coordinate, 0.0, coordinate - upper)


def segment_box_distance(start: Point, end: Point, box: Box) -> float:
    """Minimize squared separation over the segment parameter t in [0, 1].

    Box-face crossings partition the parameter range. Inside each interval,
    each coordinate contributes either zero or the square of an affine
    function. Its minimum is at an endpoint or at the projected vertex.
    """
    axes = tuple(zip(start, end, box.minimum, box.maximum))
    directions = tuple(finish - origin for origin, finish, _, _ in axes)
    if any(math.isinf(direction) for direction in directions):
        # Halving finite coordinates makes even the largest differences finite.
        scaled = tuple(tuple(value * 0.5 for value in point)
                       for point in (start, end, box.minimum, box.maximum))
        a, b, lower, upper = scaled
        return 2.0 * segment_box_distance(a, b, Box(lower, upper))

    cuts = {0.0, 1.0}
    for (origin, _, lower, upper), direction in zip(axes, directions):
        if direction:
            for face in (lower, upper):
                t = (face - origin) / direction
                if 0.0 < t < 1.0:
                    cuts.add(t)

    def coordinate_at(origin: float, finish: float, t: float) -> float:
        # Interpolating a constant coordinate can introduce a spurious ULP.
        return origin if origin == finish else (1.0 - t) * origin + t * finish

    def distance_at(t: float) -> float:
        return math.hypot(*(
            _axis_gap(coordinate_at(origin, finish, t), lower, upper)
            for origin, finish, lower, upper in axes
        ))

    ordered = sorted(cuts)
    best = min(map(distance_at, ordered))
    for left, right in zip(ordered, ordered[1:]):
        middle = (left + right) * 0.5
        offsets = []
        slopes = []
        for (origin, finish, lower, upper), slope in zip(axes, directions):
            coordinate = coordinate_at(origin, finish, middle)
            if coordinate < lower:
                offsets.append(coordinate - lower)
                slopes.append(slope)
            elif coordinate > upper:
                offsets.append(coordinate - upper)
                slopes.append(slope)
        scale = max(map(abs, slopes), default=0.0)
        if scale:
            # Normalize the slopes before taking their dot products.
            unit_slopes = [slope / scale for slope in slopes]
            numerator = sum(offset * slope for offset, slope in zip(offsets, unit_slopes)
                            if slope)
            denominator = sum(slope * slope for slope in unit_slopes)
            optimum = middle - (numerator / denominator) / scale
            if left < optimum < right:
                best = min(best, distance_at(optimum))
    return best
