"""Conservative removal of LCEDA / EasyEDA logo geometry from ISO-10303-21 STEP files."""
from __future__ import annotations

from dataclasses import dataclass
import math

MAX_STEP_BYTES = 64 * 1024 * 1024
MAX_ENTITIES = 1_000_000
_SKIP_METRIC_PREFIXES = ('DIRECTION', 'VECTOR', 'AXIS2_PLACEMENT_3D', 'AXIS1_PLACEMENT')


@dataclass(frozen=True)
class StepLogoReport:
    modified: bool
    removed_bodies: int = 0
    removed_faces: int = 0
    total_solids: int = 0

    def to_dict(self) -> dict:
        return {'modified': self.modified, 'removed_bodies': self.removed_bodies,
                'removed_faces': self.removed_faces, 'total_solids': self.total_solids}


@dataclass
class _SolidMetrics:
    id: int
    name: str
    min: list[float]
    max: list[float]
    size: list[float]
    point_count: int


@dataclass
class _Island:
    bound_id: int
    faces: list[int]
    side: int
    thickness_bucket: int
    complexity: int


def _round_half_away(value: float) -> int:
    return int(math.floor(value + 0.5)) if value >= 0 else int(math.ceil(value - 0.5))


def clean_step_logo(raw: bytes) -> tuple[bytes, StepLogoReport]:
    if not isinstance(raw, (bytes, bytearray)) or not raw or len(raw) > MAX_STEP_BYTES:
        return bytes(raw) if isinstance(raw, (bytes, bytearray)) else b'', StepLogoReport(False)
    raw = bytes(raw)
    try:
        try:
            text = raw.decode('utf-8')
            encoding = 'utf-8'
        except UnicodeDecodeError:
            text = raw.decode('latin-1')
            encoding = 'latin-1'
        cleaned, report = _clean_step_text(text)
        if not report.modified:
            return raw, report
        return cleaned.encode(encoding), report
    except Exception:
        return raw, StepLogoReport(False)


def _clean_step_text(text: str) -> tuple[str, StepLogoReport]:
    sections = _split_sections(text)
    if sections is None:
        return text, StepLogoReport(False)
    header, body, footer = sections
    statements = _parse_statements(body)
    if len(statements) > MAX_ENTITIES:
        return text, StepLogoReport(False)
    entity_map: dict[int, str] = {}
    parsed: list[tuple[str, tuple[int, str] | None]] = []
    msb_ids: list[tuple[int, str]] = []
    for statement in statements:
        definition = _split_entity_def(statement)
        parsed.append((statement, definition))
        if definition is not None:
            entity_id, rhs = definition
            entity_map[entity_id] = rhs
            if rhs.startswith('MANIFOLD_SOLID_BREP'):
                msb_ids.append((entity_id, _first_quoted(rhs) or ''))
    if not msb_ids:
        return text, StepLogoReport(False)
    total_solids = len(msb_ids)
    removed_solids = _detect_separate_logo_solids(msb_ids, entity_map) if total_solids > 1 else set()
    host_removed_bounds, removed_faces, removed_islands = _detect_merged_logo_islands(entity_map)
    if not removed_solids and not removed_faces:
        return text, StepLogoReport(False, total_solids=total_solids)
    all_removed_geometry = set(removed_solids) | set(removed_faces)
    removed_styled_items: set[int] = set()
    for entity_id, rhs in entity_map.items():
        if rhs.startswith(('STYLED_ITEM', 'OVER_RIDING_STYLED_ITEM')):
            if any(ref in all_removed_geometry for ref in _extract_refs(rhs)):
                removed_styled_items.add(entity_id)
    output: list[str] = [header, '\n']
    for statement, definition in parsed:
        if definition is not None:
            entity_id, rhs = definition
            if entity_id in removed_styled_items or entity_id in removed_solids:
                continue
            if entity_id in host_removed_bounds:
                output.append(_strip_refs_from_stmt(statement, host_removed_bounds[entity_id]))
                output.append('\n')
                continue
            if rhs.startswith('CLOSED_SHELL') and removed_faces:
                output.append(_strip_refs_from_stmt(statement, removed_faces))
                output.append('\n')
                continue
            if (rhs.startswith(('ADVANCED_BREP_SHAPE_REPRESENTATION',
                                'MANIFOLD_SURFACE_SHAPE_REPRESENTATION',
                                'SHAPE_REPRESENTATION', 'PRESENTATION_LAYER_ASSIGNMENT'))
                    and all_removed_geometry):
                output.append(_strip_refs_from_stmt(statement, all_removed_geometry))
                output.append('\n')
                continue
            if (rhs.startswith('MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION')
                    and removed_styled_items):
                output.append(_strip_refs_from_stmt(statement, removed_styled_items))
                output.append('\n')
                continue
        output.append(statement)
        output.append('\n')
    output.append(footer)
    cleaned = ''.join(output)
    if not _verify_integrity(cleaned, removed_solids, removed_styled_items, host_removed_bounds):
        return text, StepLogoReport(False, total_solids=total_solids)
    return cleaned, StepLogoReport(True, len(removed_solids) + removed_islands,
                                   len(removed_faces), total_solids)


def _detect_separate_logo_solids(msb_ids: list[tuple[int, str]],
                                 entity_map: dict[int, str]) -> set[int]:
    total_solids = len(msb_ids)
    metrics: list[_SolidMetrics] = []
    for entity_id, name in msb_ids:
        item = _compute_solid_metrics(entity_id, name, entity_map)
        if item is not None:
            metrics.append(item)
    substantial_count = 0
    largest_volume = 0.0
    largest_id = 0
    for item in metrics:
        min_dim = min(item.size)
        volume = item.size[0] * item.size[1] * item.size[2]
        if volume > largest_volume:
            largest_volume = volume
            largest_id = item.id
        if min_dim > 0.03:
            substantial_count += 1
    if substantial_count == 0:
        return set()
    remove: set[int] = set()
    for item in metrics:
        if item.id == largest_id:
            continue
        lower = item.name.lower()
        if ('lceda' in lower or 'easyeda' in lower) and min(item.size) <= 0.06:
            remove.add(item.id)
    clusters: dict[tuple[int, int], list[int]] = {}
    for item in metrics:
        if item.id == largest_id or item.point_count < 6:
            continue
        dims = sorted((item.size[axis], axis) for axis in range(3))
        thin_value, thin_axis = dims[0]
        mid_value = dims[1][0]
        max_value = dims[2][0]
        if thin_value <= 0.025 and mid_value <= 4.5 and max_value <= 4.5 and max_value >= 0.03:
            plane_mid = (item.min[thin_axis] + item.max[thin_axis]) * 0.5
            bucket = _round_half_away(plane_mid * 20.0)
            clusters.setdefault((thin_axis, bucket), []).append(item.id)
    for ids in clusters.values():
        if len(ids) >= 4:
            remove.update(ids)
    if len(remove) >= total_solids:
        return set()
    return remove


def _detect_merged_logo_islands(entity_map: dict[int, str]):
    candidate_hosts = []
    for fid, rhs in entity_map.items():
        if not rhs.startswith('ADVANCED_FACE'):
            continue
        refs = _extract_refs(rhs)
        if not refs:
            continue
        surface_rhs = entity_map.get(refs[-1])
        if surface_rhs is None or not surface_rhs.startswith('PLANE'):
            continue
        inner_bounds = [ref for ref in refs
                        if entity_map.get(ref, '').startswith('FACE_BOUND')]
        if len(inner_bounds) < 5:
            continue
        frame = _extract_plane_frame(surface_rhs, entity_map)
        if frame is not None:
            candidate_hosts.append((fid, inner_bounds, frame[0], frame[1]))
    if not candidate_hosts:
        return {}, set(), 0
    bound_edges: dict[int, list[int]] = {}
    for bid, rhs in entity_map.items():
        if not rhs.startswith(('FACE_BOUND', 'FACE_OUTER_BOUND')):
            continue
        refs = _extract_refs(rhs)
        if not refs:
            continue
        loop_rhs = entity_map.get(refs[0])
        if loop_rhs is None:
            continue
        edges: list[int] = []
        for oriented_id in _extract_refs(loop_rhs):
            oriented_rhs = entity_map.get(oriented_id)
            if oriented_rhs is None:
                continue
            for edge_id in _extract_refs(oriented_rhs):
                if entity_map.get(edge_id, '').startswith('EDGE_CURVE'):
                    edges.append(edge_id)
        bound_edges[bid] = edges
    face_edges: dict[int, list[int]] = {}
    edge_faces: dict[int, list[int]] = {}
    for fid, rhs in entity_map.items():
        if not rhs.startswith('ADVANCED_FACE'):
            continue
        edges = []
        for ref in _extract_refs(rhs):
            for edge in bound_edges.get(ref, ()):
                edges.append(edge)
                edge_faces.setdefault(edge, []).append(fid)
        face_edges[fid] = edges
    edge_points: dict[int, list[tuple[float, float, float]]] = {}
    host_removed_bounds: dict[int, set[int]] = {}
    removed_faces: set[int] = set()
    total_islands = 0
    for host_fid, inner_bounds, normal, host_d in candidate_hosts:
        islands: list[_Island] = []
        for bid in inner_bounds:
            seed_edges = bound_edges.get(bid)
            if not seed_edges:
                continue
            visited = {host_fid}
            queue: list[int] = []
            for edge in seed_edges:
                for neighbor in edge_faces.get(edge, ()):
                    if neighbor not in visited:
                        visited.add(neighbor)
                        queue.append(neighbor)
            component: list[int] = []
            too_large = False
            while queue:
                current = queue.pop()
                component.append(current)
                if len(component) > 120:
                    too_large = True
                    break
                for edge in face_edges.get(current, ()):
                    for neighbor in edge_faces.get(edge, ()):
                        if neighbor not in visited:
                            visited.add(neighbor)
                            queue.append(neighbor)
            if too_large or not component:
                continue
            d_min = math.inf
            d_max = -math.inf
            xyz_min = [math.inf, math.inf, math.inf]
            xyz_max = [-math.inf, -math.inf, -math.inf]
            point_count = 0
            for face in component:
                for edge in face_edges.get(face, ()):
                    points = edge_points.get(edge)
                    if points is None:
                        points = _collect_edge_points(edge, entity_map)
                        edge_points[edge] = points
                    for point in points:
                        distance = (point[0] * normal[0] + point[1] * normal[1]
                                    + point[2] * normal[2])
                        if distance < d_min:
                            d_min = distance
                        if distance > d_max:
                            d_max = distance
                        for axis in range(3):
                            if point[axis] < xyz_min[axis]:
                                xyz_min[axis] = point[axis]
                            if point[axis] > xyz_max[axis]:
                                xyz_max[axis] = point[axis]
                        point_count += 1
            if point_count < 6 or d_min > d_max:
                continue
            max_extent = max(xyz_max[axis] - xyz_min[axis] for axis in range(3))
            if max_extent > 4.5 or max_extent < 0.015:
                continue
            thickness = d_max - d_min
            if (len(component) == 1 and thickness <= 0.0002
                    and abs(d_min - host_d) <= 0.002 and max_extent <= 2.5
                    and len(seed_edges) >= 8):
                islands.append(_Island(bid, component, 0, 0, len(seed_edges)))
                continue
            if len(component) < 6 or not (0.0002 <= thickness <= 0.025):
                continue
            position_flush = abs(d_min - host_d) <= 0.002
            negative_flush = abs(d_max - host_d) <= 0.002
            if position_flush and d_max > host_d + 0.0001:
                side = 1
            elif negative_flush and d_min < host_d - 0.0001:
                side = -1
            else:
                continue
            islands.append(_Island(bid, component, side, _round_half_away(thickness * 500.0),
                                   len(component)))
        grouped: dict[tuple[int, int], list[int]] = {}
        for index, island in enumerate(islands):
            grouped.setdefault((island.side, island.thickness_bucket), []).append(index)
        host_bounds_to_drop: set[int] = set()
        host_faces_to_drop: set[int] = set()
        for (side, _bucket), indices in grouped.items():
            if len(indices) < 5:
                continue
            max_complexity = max(islands[index].complexity for index in indices)
            if max_complexity < (14 if side == 0 else 15):
                continue
            for index in indices:
                island = islands[index]
                host_bounds_to_drop.add(island.bound_id)
                host_faces_to_drop.update(island.faces)
                total_islands += 1
        if host_bounds_to_drop:
            for bid in inner_bounds:
                if bid in host_bounds_to_drop:
                    continue
                for edge in bound_edges.get(bid, ()):
                    if any(face in host_faces_to_drop for face in edge_faces.get(edge, ())):
                        host_bounds_to_drop.add(bid)
                        break
            host_removed_bounds[host_fid] = host_bounds_to_drop
            removed_faces.update(host_faces_to_drop)
    return host_removed_bounds, removed_faces, total_islands


def _extract_plane_frame(plane_rhs: str, entity_map: dict[int, str]):
    refs = _extract_refs(plane_rhs)
    if not refs:
        return None
    axis_rhs = entity_map.get(refs[0])
    if axis_rhs is None or not axis_rhs.startswith('AXIS2_PLACEMENT_3D'):
        return None
    axis_refs = _extract_refs(axis_rhs)
    if len(axis_refs) < 2:
        return None
    origin = _parse_vec3(entity_map.get(axis_refs[0], ''))
    raw_normal = _parse_vec3(entity_map.get(axis_refs[1], ''))
    if origin is None or raw_normal is None:
        return None
    length = math.sqrt(sum(value * value for value in raw_normal))
    if length < 1e-9:
        return None
    normal = [value / length for value in raw_normal]
    return normal, sum(origin[axis] * normal[axis] for axis in range(3))


def _collect_edge_points(edge_id: int, entity_map: dict[int, str]):
    points = []
    visited = {edge_id}
    stack = [edge_id]
    while stack:
        current = stack.pop()
        rhs = entity_map.get(current)
        if rhs is None:
            continue
        if rhs.startswith('CARTESIAN_POINT'):
            point = _parse_vec3(rhs)
            if point is not None:
                points.append(point)
            continue
        if rhs.startswith(_SKIP_METRIC_PREFIXES):
            continue
        for ref in _extract_refs(rhs):
            if ref not in visited:
                visited.add(ref)
                stack.append(ref)
    return points


def _split_sections(text: str):
    data_pos = text.find('DATA;')
    if data_pos < 0:
        return None
    data_start = data_pos + len('DATA;')
    data_end = text.find('ENDSEC;', data_start)
    if data_end < 0:
        return None
    return text[:data_start], text[data_start:data_end], text[data_end:]


def _parse_statements(data_body: str) -> list[str]:
    output: list[str] = []
    buffer: list[str] = []
    in_quote = False
    for raw_line in data_body.splitlines():
        trimmed = raw_line.strip()
        if not trimmed:
            continue
        if buffer:
            buffer.append(' ')
        for char in trimmed:
            buffer.append(char)
            if char == "'":
                in_quote = not in_quote
            elif char == ';' and not in_quote:
                statement = ''.join(buffer).strip()
                if statement:
                    output.append(statement)
                buffer = []
    remainder = ''.join(buffer).strip()
    if remainder:
        output.append(remainder)
    return output


def _split_entity_def(statement: str):
    if not statement.startswith('#'):
        return None
    rest = statement[1:]
    equals = rest.find('=')
    if equals < 0:
        return None
    try:
        entity_id = int(rest[:equals].strip())
    except ValueError:
        return None
    return entity_id, rest[equals + 1:].strip()


def _first_quoted(rhs: str) -> str | None:
    start = rhs.find("'")
    if start < 0:
        return None
    end = rhs.find("'", start + 1)
    if end < 0:
        return None
    return rhs[start + 1:end]


def _extract_refs(text: str) -> list[int]:
    refs: list[int] = []
    index = 0
    length = len(text)
    in_quote = False
    while index < length:
        char = text[index]
        if char == "'":
            in_quote = not in_quote
            index += 1
            continue
        if not in_quote and char == '#':
            index += 1
            start = index
            while index < length and text[index].isdigit():
                index += 1
            if index > start:
                try:
                    refs.append(int(text[start:index]))
                except ValueError:
                    pass
            continue
        index += 1
    return refs


def _parse_vec3(rhs: str):
    inner_start = rhs.rfind('(')
    if inner_start < 0:
        return None
    inner_end = rhs.find(')', inner_start + 1)
    if inner_end < 0:
        return None
    parts = rhs[inner_start + 1:inner_end].split(',')
    if len(parts) < 3:
        return None
    try:
        x, y, z = (float(part.strip()) for part in parts[:3])
    except ValueError:
        return None
    if math.isfinite(x) and math.isfinite(y) and math.isfinite(z):
        return (x, y, z)
    return None


def _compute_solid_metrics(root_id: int, name: str,
                           entity_map: dict[int, str]) -> _SolidMetrics | None:
    visited = {root_id}
    stack = [root_id]
    minimum = [math.inf, math.inf, math.inf]
    maximum = [-math.inf, -math.inf, -math.inf]
    point_count = 0
    while stack:
        current = stack.pop()
        rhs = entity_map.get(current)
        if rhs is None:
            continue
        if rhs.startswith('CARTESIAN_POINT'):
            point = _parse_vec3(rhs)
            if point is not None:
                for axis in range(3):
                    if point[axis] < minimum[axis]:
                        minimum[axis] = point[axis]
                    if point[axis] > maximum[axis]:
                        maximum[axis] = point[axis]
                point_count += 1
            continue
        if rhs.startswith(_SKIP_METRIC_PREFIXES):
            continue
        for ref in _extract_refs(rhs):
            if ref not in visited:
                visited.add(ref)
                stack.append(ref)
    if point_count == 0 or minimum[0] > maximum[0]:
        return None
    return _SolidMetrics(root_id, name, minimum, maximum,
                         [maximum[axis] - minimum[axis] for axis in range(3)], point_count)


def _strip_refs_from_stmt(statement: str, remove_ids: set[int]) -> str:
    output: list[str] = []
    index = 0
    length = len(statement)
    in_quote = False
    equals_seen = False
    while index < length:
        char = statement[index]
        if char == "'":
            in_quote = not in_quote
            output.append(char)
            index += 1
            continue
        if not in_quote and char == '=':
            equals_seen = True
            output.append(char)
            index += 1
            continue
        if equals_seen and not in_quote and char == '#':
            hash_position = index
            index += 1
            number_start = index
            while index < length and statement[index].isdigit():
                index += 1
            if index > number_start:
                try:
                    entity_id = int(statement[number_start:index])
                except ValueError:
                    entity_id = None
                if entity_id is not None and entity_id in remove_ids:
                    current = ''.join(output)
                    trimmed = current.rstrip()
                    if trimmed.endswith(','):
                        output = list(trimmed[:-1])
                    else:
                        next_index = index
                        while next_index < length and statement[next_index].isspace():
                            next_index += 1
                        if next_index < length and statement[next_index] == ',':
                            next_index += 1
                            while next_index < length and statement[next_index] == ' ':
                                next_index += 1
                            index = next_index
                    continue
            output.append(statement[hash_position:index])
            continue
        output.append(char)
        index += 1
    result = ''.join(output)
    return result.replace('( ,', '( ').replace('(,', '(').replace(', )', ' )')


def _verify_integrity(cleaned: str, removed_solids: set[int], removed_styled_items: set[int],
                      host_removed_bounds: dict[int, set[int]]) -> bool:
    sections = _split_sections(cleaned)
    if sections is None or 'END-ISO-10303-21;' not in sections[2]:
        return False
    statements = _parse_statements(sections[1])
    entity_map: dict[int, str] = {}
    surviving_solids: set[int] = set()
    for statement in statements:
        definition = _split_entity_def(statement)
        if definition is None:
            continue
        entity_id, rhs = definition
        entity_map[entity_id] = rhs
        if rhs.startswith('MANIFOLD_SOLID_BREP'):
            surviving_solids.add(entity_id)
    if not surviving_solids:
        return False
    for host_id in host_removed_bounds:
        rhs = entity_map.get(host_id)
        if rhs is None:
            return False
        if not any(entity_map.get(ref, '').startswith('FACE_OUTER_BOUND')
                   for ref in _extract_refs(rhs)):
            return False
    for rhs in entity_map.values():
        if rhs.startswith('ADVANCED_BREP_SHAPE_REPRESENTATION'):
            refs = _extract_refs(rhs)
            if any(ref in removed_solids for ref in refs):
                return False
            if not any(ref in surviving_solids for ref in refs):
                return False
        elif rhs.startswith('MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION'):
            if any(ref in removed_styled_items for ref in _extract_refs(rhs)):
                return False
        elif rhs.startswith('CLOSED_SHELL'):
            refs = _extract_refs(rhs)
            if len(refs) < 4 and all(entity_map.get(ref, '').startswith('ADVANCED_FACE')
                                     for ref in refs):
                return False
    return True