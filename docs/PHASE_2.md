# Deterministic planning engine

Run the offline suite, public case measurements, and synthetic benchmarks from
the repository root.

```sh
python3 -m unittest discover -s tests -q
python3 -m benchmarks.planning --public
python3 -m benchmarks.planning
```

## Architecture

A strategy accepts the immutable effective `Scene` and a validated
`PlanningConfig`. The caller chooses the strategy and receives candidate
waypoints plus diagnostics. Each invocation owns its search state and
geometry cache. Create a new `CandidatePool` and revalidate retained routes
when effective scene constraints change.

| Strategy | Algorithm |
| --- | --- |
| Direct | Emit the two requested endpoints for independent validation. |
| Visibility | Generate face, edge and corner sites around the obstacles nearest the direct segment, then lazily test graph edges during A*. Euclidean segment-to-box geometry certifies each accepted edge. |
| Sparse grid | Refine a scene-relative lattice over configured resolutions. Generate up to 26 local neighbors on demand and check explicit start and goal connections. Use Euclidean A* and prune paths whose accumulated length plus straight-line remaining distance exceeds the travel limit. |
| Diverse | Search through protected intermediate anchors in different corridors. Penalize edges farther from an anchor, try a higher clearance target, and retain multiple candidates for independent validation and selection. |
| Clearance | Establish a baseline, try the endpoint clearance bound, then refine the target across bounded visibility searches. Measure achieved clearance when prioritizing candidates. |

An obstacle-box-to-segment-envelope lower bound skips safely distant boxes.
The exact segment-to-box distances are cached by undirected segment and box.
Search caps cover expansions, queue entries, and discovered vertices. A
diagnostic budget flag can indicate a refinement or corridor allowance was
reached while the overall invocation still returned routes. The assignment's
12 generator calls are a separate budget owned by the future orchestrator.

Smoothing solves a minimum-link path over forward shortcuts in the original
waypoint chain. Each shortcut passes continuous clearance checks. Corridor
anchors survive smoothing. Long chains use a bounded set of candidate skip
lengths per waypoint. A chain with no discovered solution within 30 waypoints
is discarded.

The pool revalidates candidates against the effective scene and prefers the
largest compatible subset, then the lexicographically best tuple of rank
positions. A higher-ranked route can therefore be omitted when including it
would reduce the route count. On capacity overflow, preserve the best
compatible subset already found and fill remaining slots in rank order.
Approximate primary ties are grouped by the best primary value still
unranked. Secondary metrics use full precision.

Diversity uses both directions of sampled maximum nearest-neighbor distance.
Each polyline is sampled every 0.02 m from its start with the exact
endpoint included. The implementation uses SciPy when available, a
dependency-free balanced k-d tree otherwise, and streaming exhaustive search
above the index sample cap. Reversing a path can shift its sampling grid when
the length is not an exact multiple of 0.02 m.

An infeasibility proof can come from a failed endpoint constraint, the
straight-line lower bound, or a single obstacle forbidding a separating
cross-section along X, Y or Z. The cross-section proof checks Euclidean
distance at the four corners of the allowed rectangle. By convexity, the
corner maximum bounds the whole rectangle. The allowed rectangle is
conservatively expanded to include tolerance and the forbidden radius is
rounded inward. At zero clearance the written distance rule admits a segment
through a box with reported clearance 0 m. A positive clearance at or below
the 1e-6 m validation tolerance has the same consequence.

## Complexity

Let `O` be the obstacle count, `E` expanded nodes, `V` retained visibility
vertices, `S` the search-state cap, `K` the geometry-cache cap, `W` the
length of an unsmoothed waypoint chain, `P` the pool capacity, and `Q` the
maximum samples on one route for the comparison.

| Operation | Worst-case time | Extra space |
| --- | --- | --- |
| Visibility seed generation | O(O log V + V O) per target | O(V + K) |
| Visibility A* | O(E V (O + log S)) | O(S + K + V) |
| Sparse A* | O(E (O + log S)) with fixed neighbor degree | O(S + K) |
| Smoothing | O(W² O) on short chains, O(W log W O) with sparse shortcuts | O(W + K) |
| Candidate validation | O(W O), with at most 30 accepted waypoints | O(W) |
| Route ranking and subset selection | O(P log P + P³ + P² Q²) in the worst case | O(P² + min(Q, sample cap)) |
| Infeasibility proof | O(O) geometric checks in fixed dimensions | O(1) beyond the scene |

Diverse and clearance-aware planning repeat bounded searches and vertex
generation per target. The Python k-d tree uses O(Q log² Q) construction
time with repeated sort-and-split and O(Q) retained space below the sample
cap. Its worst-case exact nearest-neighbor query is linear.

## Public case measurements

All reported routes passed the independent validator. Case B's selected
routes stayed at or below its 4 m altitude cap. These measurements came
from the deterministic planning harness. The live agent runs and
schema-valid result files are later deliverables.

| Scene and preference | Rank | Length (m) | Minimum clearance (m) | Waypoints |
| --- | ---: | ---: | ---: | ---: |
| A shortest | 1 | 10.071076 | 0.500004 | 5 |
| A shortest | 2 | 10.071076 | 0.500004 | 4 |
| A shortest | 3 | 11.535542 | 0.500004 | 5 |
| B shortest | 1 | 10.071076 | 0.500004 | 4 |
| B shortest | 2 | 10.071068 | 0.500000 | 4 |
| B shortest | 3 | 11.535542 | 0.500004 | 5 |
| B clearance | 1 | 18.000008 | 3.000000 | 4 |
| B clearance | 2 | 12.806248 | 1.093216 | 3 |
| B clearance | 3 | 10.721807 | 0.800004 | 4 |

The minimum pairwise sampled separation was 1.767781 m for A and B shortest,
and 2.197557 m for B clearance. The rounded table can hide full-precision
secondary differences within primary tie groups. Case C was proven
infeasible using the allowed cross-section at X = 5 m.

## Synthetic benchmark

Measured on Python 3.14.6, macOS 13.5 arm64, with seed 812 and median of three
runs. All scenarios used at most 400 expansions, 600 search states, 64
visibility vertices and 512 cached distances per invocation. The tight-grid
runs used one expansion. Latency covers strategy execution. Peak KiB is
Python allocation traced in a separate deterministic repeat. Exact checks
count calls into segment-to-box geometry after cache lookups. Validation and
proof classification ran outside the measured strategy.

| Obstacles | Strategy | Outcome | Median ms | Expanded | Exact checks | Broad checks | Candidates / valid | Peak KiB | Budget cut |
| ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | Diverse | Feasible | 8.43 | 66 | 265 | 815 | 8 / 8 | 63.5 | No |
| 1 | Grid, wall | Infeasible | 32.43 | 400 | 568 | 2415 | 0 / 0 | 235.5 | Yes |
| 1 | Grid, tight budget | Unresolved | 0.23 | 1 | 1 | 29 | 0 / 0 | 7.4 | Yes |
| 10 | Diverse | Feasible | 52.04 | 68 | 2319 | 12985 | 7 / 7 | 147.3 | Yes |
| 10 | Grid, wall | Infeasible | 47.93 | 400 | 568 | 19011 | 0 / 0 | 288.3 | Yes |
| 10 | Grid, tight budget | Unresolved | 0.62 | 1 | 1 | 281 | 0 / 0 | 7.2 | Yes |
| 50 | Diverse | Feasible | 178.84 | 88 | 4948 | 64058 | 7 / 7 | 166.1 | Yes |
| 50 | Grid, wall | Infeasible | 96.29 | 400 | 568 | 92771 | 0 / 0 | 229.0 | Yes |
| 50 | Grid, tight budget | Unresolved | 1.19 | 1 | 1 | 1401 | 0 / 0 | 7.2 | Yes |
| 100 | Diverse | Feasible | 196.70 | 109 | 6342 | 131206 | 5 / 5 | 216.1 | Yes |
| 100 | Grid, wall | Infeasible | 157.11 | 400 | 568 | 184971 | 0 / 0 | 233.2 | Yes |
| 100 | Grid, tight budget | Unresolved | 2.13 | 1 | 1 | 2801 | 0 / 0 | 7.2 | Yes |

Wall outcomes use the independent proof. Tight-budget runs found no route
and produced no proof. Obstacle counts increase the number of broad-phase
checks in the measured search. The table describes these synthetic scenes
and configurations.

## Limits and remaining work

- Bounded graph vertices and grid resolutions can miss feasible corridors.
  Alternate target searches and refined grids increase coverage within budget.
- Clearance refinement can miss achievable targets because the sampled
  graph changes with the threshold. Penalized search keeps one label per
  point and can discard alternatives with more remaining travel distance.
- The proof covers single-box separators. More general obstacle unions can
  remain unresolved.
- Candidate eviction can remove a route that would have been useful with a
  later candidate. Selection is exhaustive over retained routes only.
- Exact sampling above the index cap trades latency for bounded memory.
  SciPy was unavailable in the test environment and the Python fallback
  was exercised offline.
- Phase 3 adds the LLM adapters, tools and agent budgets. Phases 4–6 add the
  CLI, persistence, schema-checked results, logs, required live runs, and
  submission documentation.
