"""UI contract checks. They do not connect to Home Assistant."""
import subprocess
import sys
import unittest
from build_ui import CAT, HERE, make_dashboard, make_scripts
import yaml

class UIContract(unittest.TestCase):
    def test_generated_sources(self):
        for fname,gen in [("package.yaml",make_scripts),("dashboard.yaml",make_dashboard)]:
            self.assertEqual(yaml.safe_load((HERE/fname).read_text(encoding="utf8")),gen())
    def test_wrapper_targets(self):
        scripts=make_scripts()["script"]
        self.assertEqual(len(CAT),len(scripts))
        for k in CAT:
            wrapper=scripts["unified_heating_"+k]
            self.assertEqual(wrapper["sequence"][0]["action"],"unified_heating."+k)
            self.assertEqual(wrapper["sequence"][-1]["response_variable"],"report")
            if "boost" in k or "drying" in k:self.assertTrue(wrapper["fields"]["room"]["required"])
        self.assertEqual(scripts["unified_heating_start_boost"]["fields"]["minutes"]["selector"]["number"]["max"],30)
    def test_no_raw_relay_controls(self):
        for v in make_dashboard()["views"]:
            for c in v["cards"]:
                for button in c.get("cards",[]):
                    action=button["tap_action"]
                    self.assertTrue(action["perform_action"].startswith("script.unified_heating_"))
                    if action["perform_action"].endswith("start_boost"):self.assertIn("confirmation",action)
    def test_cli_rejects_bad_arguments_before_network(self):
        cli=HERE.parent/"cli/heating.py"
        for args in [["start_boost"],["request_drying","--room","kitchen"],["start_boost","--room","utility","--minutes","31"]]:
            self.assertEqual(subprocess.run([sys.executable,str(cli),*args],capture_output=True).returncode,2)

if __name__=="__main__":unittest.main()
