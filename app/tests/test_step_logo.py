"""Conservative STEP logo stripping tests."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lcsc3d.models.step_logo import StepLogoReport, clean_step_logo


HEADER = "ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n"
FOOTER = "ENDSEC;\nEND-ISO-10303-21;\n"


def box_solid(base, name, x0, y0, z0, x1, y1, z1, styled=False):
    points = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0),
              (x0, y1, z0), (x0, y0, z1), (x1, y1, z1)]
    lines = [f"#{base} = MANIFOLD_SOLID_BREP ( '{name}', #{base + 1} ) ;",
             f"#{base + 1} = CLOSED_SHELL ( '', ( #{base + 2}, #{base + 3}, #{base + 4}, "
             f"#{base + 5}, #{base + 6}, #{base + 7} ) ) ;"]
    for offset, (x, y, z) in enumerate(points, start=2):
        lines.append(f"#{base + offset} = CARTESIAN_POINT ( '', ( {x}, {y}, {z} ) ) ;")
    if styled:
        lines.append(f"#{base + 50} = STYLED_ITEM ( 'NONE', ( #999 ), #{base} ) ;")
    return "\n".join(lines) + "\n"


def separate_logo_step():
    body = [box_solid(10, 'MainBody', 0.0, 0.0, 0.0, 10.0, 8.0, 3.25)]
    for index in range(1, 6):
        x0 = index * 0.5
        body.append(box_solid(index * 100, f'Logo[{index}]', x0, 1.0, 3.250,
                              x0 + 0.25, 1.3, 3.251, styled=True))
    body.append("#900 = ADVANCED_BREP_SHAPE_REPRESENTATION ( 'TypeC', ( #10, #100, #200, "
                "#300, #400, #500, #998 ), #997 ) ;")
    body.append("#910 = MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION ( '', ( #150, "
                "#250, #350, #450, #550, #950 ), #997 ) ;")
    return HEADER + "\n".join(body) + "\n" + FOOTER


def plane_entities(base=9000, z=3.25):
    return "\n".join([
        f"#{base} = PLANE ( '', #{base + 1} ) ;",
        f"#{base + 1} = AXIS2_PLACEMENT_3D ( '', #{base + 2}, #{base + 3}, #{base + 4} ) ;",
        f"#{base + 2} = CARTESIAN_POINT ( '', ( 0.0, 0.0, {z} ) ) ;",
        f"#{base + 3} = DIRECTION ( '', ( 0.0, 0.0, 1.0 ) ) ;",
        f"#{base + 4} = DIRECTION ( '', ( 1.0, 0.0, 0.0 ) ) ;",
    ]) + "\n"


def edge_loop(base, edge_ids):
    lines = [f"#{base} = EDGE_LOOP ( '', ( " + ", ".join(f"#{base + i}" for i in range(1, len(edge_ids) + 1)) + " ) ) ;"]
    for i, edge in enumerate(edge_ids, start=1):
        lines.append(f"#{base + i} = ORIENTED_EDGE ( '', *, *, #{edge}, .T. ) ;")
    return "\n".join(lines) + "\n"


def edge_curve(base, p1, p2, point_base):
    x1, y1, z1 = p1
    x2, y2, z2 = p2
    return "\n".join([
        f"#{base} = EDGE_CURVE ( '', #{point_base}, #{point_base + 1}, #{point_base + 2}, .T. ) ;",
        f"#{point_base} = CARTESIAN_POINT ( '', ( {x1}, {y1}, {z1} ) ) ;",
        f"#{point_base + 1} = CARTESIAN_POINT ( '', ( {x2}, {y2}, {z2} ) ) ;",
        f"#{point_base + 2} = LINE ( '', #{point_base}, #{point_base + 3} ) ;",
        f"#{point_base + 3} = DIRECTION ( '', ( 1.0, 0.0, 0.0 ) ) ;",
    ]) + "\n"


def merged_logo_step():
    lines = [plane_entities()]
    lines.append("#10 = MANIFOLD_SOLID_BREP ( 'Main', #11 ) ;")
    face_ids = [20, 30, 31, 32, 33]
    island_faces = []
    entity_lines = []
    next_base = 1000
    host_bounds = [21]
    for glyph in range(5):
        x0 = glyph * 0.6
        edge_ids = []
        for offset in range(4):
            edge_id = next_base
            point_base = next_base + 10
            points = [((x0, 0.0, 3.25), (x0 + 0.4, 0.0, 3.25)),
                      ((x0 + 0.4, 0.0, 3.25), (x0 + 0.4, 0.4, 3.251)),
                      ((x0 + 0.4, 0.4, 3.251), (x0, 0.4, 3.251)),
                      ((x0, 0.4, 3.251), (x0, 0.0, 3.25))][offset]
            entity_lines.append(edge_curve(edge_id, points[0], points[1], point_base))
            edge_ids.append(edge_id)
            next_base += 20
        loop_base = next_base + 100
        entity_lines.append(edge_loop(loop_base, edge_ids))
        inner_bound = next_base + 50
        entity_lines.append(f"#{inner_bound} = FACE_BOUND ( '', #{loop_base}, .T. ) ;")
        host_bounds.append(inner_bound)
        face_count = 15 if glyph == 0 else 6
        for _ in range(face_count):
            face_id = next_base + 200 + len(island_faces)
            island_faces.append(face_id)
            entity_lines.append(
                f"#{face_id} = ADVANCED_FACE ( '', ( #{inner_bound} ), #9000, .T. ) ;")
        next_base += 2000
    outer_loop = 900
    entity_lines.append(f"#{outer_loop} = EDGE_LOOP ( '', ( ) ) ;")
    entity_lines.append(f"#21 = FACE_OUTER_BOUND ( '', #{outer_loop}, .T. ) ;")
    host_bound_text = ", ".join(f"#{value}" for value in host_bounds)
    entity_lines.append(f"#20 = ADVANCED_FACE ( '', ( {host_bound_text} ), #9000, .T. ) ;")
    for dummy in (30, 31, 32, 33):
        entity_lines.append(f"#{dummy} = ADVANCED_FACE ( '', ( ), #9000, .T. ) ;")
    shell_faces = [20, 30, 31, 32, 33] + island_faces
    entity_lines.append("#11 = CLOSED_SHELL ( '', ( " + ", ".join(f"#{f}" for f in shell_faces) + " ) ) ;")
    styled_id = 8000
    entity_lines.append(f"#{styled_id} = STYLED_ITEM ( '', ( #8001 ), #{island_faces[0]} ) ;")
    entity_lines.append("#8002 = MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION ( '', ( #8000, #8009 ), #9001 ) ;")
    entity_lines.append("#8500 = ADVANCED_BREP_SHAPE_REPRESENTATION ( 'QFN', ( #10, #8501 ), #9001 ) ;")
    lines.extend(entity_lines)
    return HEADER + "\n".join(lines) + "\n" + FOOTER, island_faces


def coplanar_logo_step():
    lines = [plane_entities()]
    entity_lines = []
    host_bounds = [21]
    shell_faces = [20, 30, 31, 32, 33]
    patch_faces = []
    next_base = 2000
    edge_count = 14
    for glyph in range(5):
        x0 = glyph * 0.6
        edge_ids = []
        for index in range(edge_count):
            edge_id = next_base
            point_base = next_base + 10
            x1 = x0 + (index % 3) * 0.2
            y1 = (index % 2) * 0.2
            entity_lines.append(edge_curve(edge_id, (x1, y1, 3.25),
                                           (x1 + 0.15, y1 + 0.1, 3.25), point_base))
            edge_ids.append(edge_id)
            next_base += 20
        loop_base = next_base + 100
        entity_lines.append(edge_loop(loop_base, edge_ids))
        inner_bound = next_base + 50
        entity_lines.append(f"#{inner_bound} = FACE_BOUND ( '', #{loop_base}, .T. ) ;")
        host_bounds.append(inner_bound)
        patch_face = next_base + 200
        patch_faces.append(patch_face)
        shell_faces.append(patch_face)
        entity_lines.append(f"#{patch_face} = ADVANCED_FACE ( '', ( #{inner_bound} ), #9000, .T. ) ;")
        next_base += 1000
    entity_lines.append("#900 = EDGE_LOOP ( '', ( ) ) ;")
    entity_lines.append("#21 = FACE_OUTER_BOUND ( '', #900, .T. ) ;")
    entity_lines.append("#20 = ADVANCED_FACE ( '', ( " + ", ".join(f"#{b}" for b in host_bounds) +
                        " ), #9000, .T. ) ;")
    for dummy in (30, 31, 32, 33):
        entity_lines.append(f"#{dummy} = ADVANCED_FACE ( '', ( ), #9000, .T. ) ;")
    entity_lines.append("#11 = CLOSED_SHELL ( '', ( " + ", ".join(f"#{f}" for f in shell_faces) + " ) ) ;")
    entity_lines.append("#10 = MANIFOLD_SOLID_BREP ( 'Main', #11 ) ;")
    entity_lines.append("#8500 = ADVANCED_BREP_SHAPE_REPRESENTATION ( 'QFN', ( #10, #8501 ), #9001 ) ;")
    lines.extend(entity_lines)
    return HEADER + "\n".join(lines) + "\n" + FOOTER, patch_faces


class StepLogoCleanerTests(unittest.TestCase):
    def test_removes_separate_coplanar_thin_logo_cluster(self):
        cleaned, report = clean_step_logo(separate_logo_step().encode('utf-8'))
        self.assertIsInstance(report, StepLogoReport)
        self.assertTrue(report.modified)
        self.assertEqual(report.total_solids, 6)
        self.assertEqual(report.removed_bodies, 5)
        self.assertEqual(report.removed_faces, 0)
        text = cleaned.decode('utf-8')
        self.assertIn("#10 = MANIFOLD_SOLID_BREP", text)
        self.assertNotIn("#100 = MANIFOLD_SOLID_BREP", text)
        self.assertIn("( #10, #998 )", text)
        self.assertIn("( #950 )", text)
        self.assertNotIn("#150 = STYLED_ITEM", text)
        again, second = clean_step_logo(cleaned)
        self.assertFalse(second.modified)
        self.assertEqual(again, cleaned)

    def test_removes_explicitly_named_thin_lceda_easyeda_solid(self):
        for name in ('LCEDA_Logo', 'EasyEDA_logo'):
            with self.subTest(name=name):
                step = (HEADER + box_solid(10, 'MainBody', 0.0, 0.0, 0.0, 10.0, 8.0, 3.25) +
                        box_solid(100, name, 1.0, 1.0, 3.25, 6.0, 5.0, 3.251) +
                        "#900 = ADVANCED_BREP_SHAPE_REPRESENTATION ( 'P', ( #10, #100 ), #997 ) ;\n" +
                        FOOTER)
                cleaned, report = clean_step_logo(step.encode('utf-8'))
                self.assertTrue(report.modified)
                self.assertEqual(report.removed_bodies, 1)
                self.assertEqual(report.total_solids, 2)
                self.assertNotIn("#100 = MANIFOLD_SOLID_BREP", cleaned.decode('utf-8'))

    def test_heals_merged_paper_thin_logo_islands_on_host_face(self):
        step, island_faces = merged_logo_step()
        cleaned, report = clean_step_logo(step.encode('utf-8'))
        self.assertTrue(report.modified)
        self.assertEqual(report.total_solids, 1)
        self.assertEqual(report.removed_faces, 39)
        self.assertEqual(report.removed_bodies, 5)
        text = cleaned.decode('utf-8')
        host_line = next(line for line in text.splitlines() if line.startswith('#20 = ADVANCED_FACE'))
        self.assertEqual(host_line, "#20 = ADVANCED_FACE ( '', ( #21 ), #9000, .T. ) ;")
        shell_line = next(line for line in text.splitlines() if line.startswith('#11 = CLOSED_SHELL'))
        self.assertEqual(shell_line, "#11 = CLOSED_SHELL ( '', ( #20, #30, #31, #32, #33 ) ) ;")
        for face in island_faces:
            self.assertNotIn(f"#{face}", shell_line)
        self.assertNotIn("#8000 = STYLED_ITEM", text)
        self.assertIn("( #8009 )", text)
        self.assertNotIn("#8000", next(line for line in text.splitlines() if line.startswith('#8002')))

    def test_removes_coplanar_flush_logo_patch_faces(self):
        step, patch_faces = coplanar_logo_step()
        cleaned, report = clean_step_logo(step.encode('utf-8'))
        self.assertTrue(report.modified)
        self.assertEqual(report.removed_faces, 5)
        self.assertEqual(report.removed_bodies, 5)
        text = cleaned.decode('utf-8')
        host_line = next(line for line in text.splitlines() if line.startswith('#20 = ADVANCED_FACE'))
        self.assertEqual(host_line, "#20 = ADVANCED_FACE ( '', ( #21 ), #9000, .T. ) ;")
        shell_line = next(line for line in text.splitlines() if line.startswith('#11 = CLOSED_SHELL'))
        self.assertEqual(shell_line, "#11 = CLOSED_SHELL ( '', ( #20, #30, #31, #32, #33 ) ) ;")
        for face in patch_faces:
            self.assertNotIn(f"#{face}", shell_line)

    def test_preserves_normal_thickness_pins_and_thick_named_body(self):
        body = [box_solid(10, 'MainBody', 0.0, 0.0, 0.0, 10.0, 8.0, 3.25)]
        for index in range(1, 7):
            body.append(box_solid(index * 100, f'Pin[{index}]', 0.0, 0.0, -0.2,
                                  0.2, 0.4, 0.0))
        body.append(box_solid(800, 'LCEDA_Thick', 1.0, 1.0, 3.0, 3.0, 3.0, 3.5))
        step = (HEADER + "\n".join(body) +
                "\n#900 = ADVANCED_BREP_SHAPE_REPRESENTATION ( 'QFN', ( #10, #100, #200, #300, "
                "#400, #500, #600, #800 ), #997 ) ;\n" + FOOTER)
        cleaned, report = clean_step_logo(step.encode('utf-8'))
        self.assertFalse(report.modified)
        self.assertEqual(report.removed_bodies, 0)
        self.assertEqual(report.total_solids, 8)
        self.assertEqual(cleaned, step.encode('utf-8'))

    def test_corrupt_or_no_logo_input_is_returned_unchanged(self):
        for raw in (b'', b'not a step file', b'ISO-10303-21;\nHEADER;\nDATA;\n#1 = X',
                    (HEADER + box_solid(10, 'Main', 0.0, 0.0, 0.0, 1.0, 1.0, 1.0) + FOOTER).encode('utf-8')):
            with self.subTest(raw=raw[:20]):
                result, report = clean_step_logo(raw)
                self.assertEqual(result, raw)
                self.assertFalse(report.modified)
                self.assertEqual(report.removed_bodies, 0)

    def test_non_utf8_bytes_roundtrip_without_corruption(self):
        raw = (b"ISO-10303-21;\nHEADER;\nFILE_NAME('" + bytes([0xB2, 0xE2, 0xCA, 0xD4]) +
               b".step','',(''),(''),'','','');\nENDSEC;\nDATA;\n"
               b"#10 = ADVANCED_BREP_SHAPE_REPRESENTATION ( 'R', ( #100, #200, #201, #202, #203 ), #1 ) ;\n"
               b"#100 = MANIFOLD_SOLID_BREP ( 'Body', #101 ) ;\n"
               b"#101 = CLOSED_SHELL ( '', ( #102, #103 ) ) ;\n"
               b"#102 = CARTESIAN_POINT ( '', ( 0.0, 0.0, 0.0 ) ) ;\n"
               b"#103 = CARTESIAN_POINT ( '', ( 10.0, 8.0, 3.25 ) ) ;\n")
        for index in range(4):
            base = 200 + index
            point_base = 1000 + index * 10
            x0 = index * 0.6
            raw += (
                f"#{base} = MANIFOLD_SOLID_BREP ( 'Logo{index}', #{point_base} ) ;\n"
                f"#{point_base} = CLOSED_SHELL ( '', ( #{point_base + 1}, #{point_base + 2}, "
                f"#{point_base + 3}, #{point_base + 4}, #{point_base + 5}, #{point_base + 6} ) ) ;\n"
                f"#{point_base + 1} = CARTESIAN_POINT ( '', ( {x0}, 0.0, 3.250 ) ) ;\n"
                f"#{point_base + 2} = CARTESIAN_POINT ( '', ( {x0 + 0.4}, 0.0, 3.250 ) ) ;\n"
                f"#{point_base + 3} = CARTESIAN_POINT ( '', ( {x0 + 0.4}, 0.5, 3.250 ) ) ;\n"
                f"#{point_base + 4} = CARTESIAN_POINT ( '', ( {x0}, 0.0, 3.251 ) ) ;\n"
                f"#{point_base + 5} = CARTESIAN_POINT ( '', ( {x0 + 0.4}, 0.5, 3.251 ) ) ;\n"
                f"#{point_base + 6} = CARTESIAN_POINT ( '', ( {x0}, 0.5, 3.251 ) ) ;\n"
            ).encode('ascii')
        raw += b"ENDSEC;\nEND-ISO-10303-21;\n"
        with self.assertRaises(UnicodeDecodeError):
            raw.decode('utf-8')
        cleaned, report = clean_step_logo(raw)
        self.assertTrue(report.modified)
        self.assertEqual(report.removed_bodies, 4)
        self.assertIn(bytes([0xB2, 0xE2, 0xCA, 0xD4]), cleaned)
        self.assertIn(b"( #100 )", cleaned)
        self.assertNotIn(b"#200 = MANIFOLD_SOLID_BREP", cleaned)


if __name__ == '__main__':
    unittest.main()