import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WEB_ROOT = ROOT / "src" / "mnemos" / "web"
MODEL_ROOT = WEB_ROOT / "assets" / "live2d" / "whale" / "model"
MODEL_INSTALLED = (MODEL_ROOT / "c_0120.model3.json").is_file()


class WhaleAvatarAssetTests(unittest.TestCase):
    def test_default_avatar_points_to_whale_model(self):
        config = (ROOT / "config.example.toml").read_text(encoding="utf-8")
        self.assertIn(
            'model_url = "/assets/live2d/whale/model/c_0120.model3.json"',
            config,
        )

    @unittest.skipUnless(MODEL_INSTALLED, "third-party model assets are not installed")
    def test_model_references_exist(self):
        model_path = MODEL_ROOT / "c_0120.model3.json"
        model = json.loads(model_path.read_text(encoding="utf-8"))
        refs = model["FileReferences"]

        files = [refs["Moc"], refs["Physics"], refs["DisplayInfo"]]
        files.extend(refs["Textures"])
        files.extend(item["File"] for group in refs["Motions"].values() for item in group)
        files.extend(item["File"] for item in refs["Expressions"])

        missing = sorted(
            name for name in files if not (MODEL_ROOT / name).is_file()
        )
        self.assertEqual([], missing)

    @unittest.skipUnless(MODEL_INSTALLED, "third-party model assets are not installed")
    def test_required_emotion_expressions_are_declared(self):
        model = json.loads(
            (MODEL_ROOT / "c_0120.model3.json").read_text(encoding="utf-8")
        )
        names = {item["Name"] for item in model["FileReferences"]["Expressions"]}
        self.assertTrue(
            {
                "星星眼",
                "开心兴奋",
                "问号",
                "悲伤",
                "脸红",
                "呆呆眼",
                "闭眼口水",
                "双手比耶",
            }.issubset(names)
        )

    def test_license_and_attribution_are_vendored(self):
        whale_root = MODEL_ROOT.parent
        for name in ("LICENSE-MODEL", "MODEL_LICENSE.md", "使用须知.txt"):
            self.assertTrue((whale_root / name).is_file(), name)


if __name__ == "__main__":
    unittest.main()