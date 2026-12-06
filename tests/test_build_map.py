import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tools.build_map as map_builder
from tools.build_map import world_coordinate_system, main


class WorldMapCoordinateSystemTests(unittest.TestCase):
    def test_world_coordinate_system_is_fixed_and_not_raster_derived(self):
        self.assertEqual(world_coordinate_system(), {
            "type": "minecraft-world-block-centers",
            "minX": -3008,
            "maxX": 3007,
            "minZ": -3008,
            "maxZ": 3007,
        })
        # The coordinate-system helper takes no image dimensions by design.

    def test_full_builder_keeps_world_geometry_for_different_square_resolution(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_image = root / "source.png"
            public_dir = root / "public"
            Image.new("RGB", (2048, 2048), (24, 48, 72)).save(source_image, optimize=True)

            with patch.dict(os.environ, {"MAP_VERSION": "integration-test"}):
                with patch.object(sys, "argv", ["build_map.py", str(source_image), str(public_dir)]):
                    self.assertEqual(main(), 0)

            manifest_path = public_dir / "world-map" / "manifest.json"
            self.assertTrue(manifest_path.is_file())
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            source = manifest["source"]
            self.assertEqual(manifest["mapVersion"], "integration-test")
            self.assertNotIn("futureSources", manifest)
            self.assertEqual((source["width"], source["height"]), (2048, 2048))
            self.assertEqual(source["coordinateSystem"], world_coordinate_system())
            self.assertNotIn("width", source["coordinateSystem"])
            self.assertNotIn("height", source["coordinateSystem"])
            self.assertEqual(source["maxLevel"], 11)
            version_dir = public_dir / "world-map" / "versions" / "integration-test"
            self.assertTrue((version_dir / "preview.webp").is_file())
            tiles_dir = version_dir / "tiles" / "11"
            self.assertTrue((tiles_dir / "0_0.webp").is_file())
            self.assertTrue((tiles_dir / "3_3.webp").is_file())
            self.assertGreater(manifest["generated"]["tileCount"], 0)

    def test_builder_rejects_non_square_raster_without_redefining_world_coordinates(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_image = root / "source.png"
            public_dir = root / "public"
            Image.new("RGB", (2048, 1024), (24, 48, 72)).save(source_image, optimize=True)

            with patch.dict(os.environ, {"MAP_VERSION": "non-square-test"}):
                with patch.object(sys, "argv", ["build_map.py", str(source_image), str(public_dir)]):
                    with self.assertRaises(SystemExit) as error:
                        main()
            self.assertIn("must be square", str(error.exception))


    def test_generated_pyramid_has_expected_tile_count_and_valid_webp_tiles(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_image = root / "source.png"
            public_dir = root / "public"
            Image.new("RGB", (2048, 2048), (90, 120, 150)).save(source_image)

            with patch.dict(os.environ, {"MAP_VERSION": "pyramid-test"}):
                with patch.object(sys, "argv", ["build_map.py", str(source_image), str(public_dir)]):
                    self.assertEqual(main(), 0)

            manifest = json.loads(
                (public_dir / "world-map" / "manifest.json").read_text(encoding="utf-8")
            )
            version_dir = public_dir / "world-map" / "versions" / "pyramid-test"
            tile_files = sorted((version_dir / "tiles").glob("*/*.webp"))

            # For a 2048px image and 512px tiles: ten 1-tile levels,
            # one 2x2 level, and one 4x4 level.
            self.assertEqual(manifest["generated"]["tileCount"], 30)
            self.assertEqual(len(tile_files), 30)
            for tile_path in tile_files:
                with Image.open(tile_path) as tile:
                    self.assertEqual(tile.format, "WEBP")
                    self.assertLessEqual(tile.width, 512)
                    self.assertLessEqual(tile.height, 512)
                    self.assertGreater(tile.width, 0)
                    self.assertGreater(tile.height, 0)

            with Image.open(version_dir / "preview.webp") as preview:
                self.assertEqual(preview.format, "WEBP")
                self.assertLessEqual(max(preview.size), 1200)

    def test_invalid_version_is_rejected_before_output_directory_is_created(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_image = root / "source.png"
            public_dir = root / "public"
            Image.new("RGB", (16, 16), (1, 2, 3)).save(source_image)

            with patch.dict(os.environ, {"MAP_VERSION": "../unsafe"}):
                with patch.object(sys, "argv", ["build_map.py", str(source_image), str(public_dir)]):
                    with self.assertRaisesRegex(SystemExit, "MAP_VERSION"):
                        main()

            self.assertFalse((public_dir / "world-map").exists())


    def test_builder_rejects_raster_over_pixel_budget_before_decoding(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_image = root / "source.png"
            public_dir = root / "public"
            Image.new("RGB", (11, 11), (12, 34, 56)).save(source_image)

            with patch.dict(os.environ, {"MAP_VERSION": "pixel-limit-test"}):
                with patch.object(map_builder, "MAX_RASTER_PIXELS", 100):
                    with patch.object(sys, "argv", ["build_map.py", str(source_image), str(public_dir)]):
                        with self.assertRaisesRegex(SystemExit, "maximum pixel count"):
                            main()

            self.assertFalse(
                (public_dir / "world-map" / "versions" / "pixel-limit-test" / "preview.webp").exists()
            )


    def test_builder_rejects_unsupported_image_format(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_image = root / "source.gif"
            public_dir = root / "public"
            Image.new("RGB", (16, 16), (1, 2, 3)).save(source_image, format="GIF")

            with patch.dict(os.environ, {"MAP_VERSION": "unsupported-format-test"}):
                with patch.object(sys, "argv", ["build_map.py", str(source_image), str(public_dir)]):
                    with self.assertRaisesRegex(SystemExit, "PNG, JPEG or WebP"):
                        main()

            self.assertFalse(
                (public_dir / "world-map" / "versions" / "unsupported-format-test" / "preview.webp").exists()
            )



    def test_invalid_new_version_preserves_the_current_published_map(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_image = root / "invalid.png"
            public_dir = root / "public"
            map_root = public_dir / "world-map"
            stable_dir = map_root / "versions" / "stable-version"
            (stable_dir / "tiles" / "0").mkdir(parents=True)
            (stable_dir / "preview.webp").write_bytes(b"stable-preview")
            (stable_dir / "tiles" / "0" / "0_0.webp").write_bytes(b"stable-tile")
            manifest = {
                "mapVersion": "stable-version",
                "source": {"width": 2048, "height": 2048},
                "generated": {"tileCount": 1},
            }
            manifest_path = map_root / "manifest.json"
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            Image.new("RGB", (2048, 1024), (24, 48, 72)).save(source_image)

            with patch.dict(os.environ, {"MAP_VERSION": "candidate-version"}):
                with patch.object(sys, "argv", ["build_map.py", str(source_image), str(public_dir)]):
                    with self.assertRaisesRegex(SystemExit, "must be square"):
                        main()

            self.assertEqual(json.loads(manifest_path.read_text(encoding="utf-8")), manifest)
            self.assertEqual((stable_dir / "preview.webp").read_bytes(), b"stable-preview")
            self.assertEqual((stable_dir / "tiles" / "0" / "0_0.webp").read_bytes(), b"stable-tile")
            self.assertFalse((map_root / "versions" / "candidate-version").exists())

    def test_existing_version_is_not_overwritten_when_manifest_points_elsewhere(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_image = root / "source.png"
            public_dir = root / "public"
            map_root = public_dir / "world-map"
            existing_dir = map_root / "versions" / "candidate-version"
            existing_dir.mkdir(parents=True)
            preview = existing_dir / "preview.webp"
            preview.write_bytes(b"previous-version")
            manifest = {"mapVersion": "stable-version"}
            manifest_path = map_root / "manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            Image.new("RGB", (16, 16), (1, 2, 3)).save(source_image)

            with patch.dict(os.environ, {"MAP_VERSION": "candidate-version"}):
                with patch.object(sys, "argv", ["build_map.py", str(source_image), str(public_dir)]):
                    with self.assertRaisesRegex(SystemExit, "MAP_VERSION already exists"):
                        main()

            self.assertEqual(preview.read_bytes(), b"previous-version")
            self.assertEqual(json.loads(manifest_path.read_text(encoding="utf-8")), manifest)

    def test_rerunning_an_already_published_version_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_image = root / "unused-invalid.png"
            public_dir = root / "public"
            map_root = public_dir / "world-map"
            version_dir = map_root / "versions" / "stable-version"
            (version_dir / "tiles" / "0").mkdir(parents=True)
            preview = version_dir / "preview.webp"
            preview.write_bytes(b"published-preview")
            (version_dir / "tiles" / "0" / "0_0.webp").write_bytes(b"published-tile")
            manifest_path = map_root / "manifest.json"
            manifest_path.write_text(json.dumps({"mapVersion": "stable-version", "generated": {"tileCount": 1}}), encoding="utf-8")

            with patch.dict(os.environ, {"MAP_VERSION": "stable-version"}):
                with patch.object(sys, "argv", ["build_map.py", str(source_image), str(public_dir)]):
                    self.assertEqual(main(), 0)

            self.assertEqual(preview.read_bytes(), b"published-preview")
            self.assertEqual(json.loads(manifest_path.read_text(encoding="utf-8"))["mapVersion"], "stable-version")


if __name__ == "__main__":
    unittest.main()


