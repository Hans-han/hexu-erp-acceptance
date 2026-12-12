"""No Docker daemon required. All database files and credentials are temporary."""
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import company_deploy as deploy
from company_guard import guard
import server


class CompanyDeploymentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "companies"
        self.specs = ["east=east.example.test","west=west.example.test"]

    def test_generated_projects_have_separate_web_data_and_passwords(self):
        self.assertEqual(deploy.create(self.root,self.specs), 2)
        with self.assertRaises(FileExistsError):
            deploy.create(self.root,self.specs)
        def config(name):
            return json.loads((self.root/name/"compose.json").read_text())
        east, west, gateway = map(config, ("east","west","gateway"))
        for key in ("name","networks","volumes"):
            self.assertNotEqual(east[key],west[key])
        for code, project in (("east",east),("west",west)):
            self.assertEqual(gateway["networks"][code]["name"],project["networks"]["edge"]["name"])
            self.assertEqual(project["services"]["init"]["environment"]["ERP_ADMIN_USER"],"admin-"+code)
            for name, service in project["services"].items():
                self.assertNotIn("ports", service)
                self.assertEqual(service["volumes"], ["data:/data"])
                self.assertEqual("env_file" in service, name=="init")
        shutil.copyfile(self.root/"east/admin.env", self.root/"west/admin.env")
        with self.assertRaisesRegex(ValueError,"共用密码"):
            deploy.check(self.root)

    def test_refuse_changed_mount_or_insecure_credentials(self):
        deploy.create(self.root,self.specs)
        password = self.root/"west/admin.env"
        password.chmod(0o640)
        with self.assertRaises(ValueError):
            deploy.check(self.root)
        password.chmod(0o600)
        east = self.root/"east/compose.json"
        tampered = json.loads(east.read_text())
        tampered["volumes"] = json.loads((self.root/"west/compose.json").read_text())["volumes"]
        east.write_text(json.dumps(tampered,indent=2)+"\n")
        with self.assertRaisesRegex(ValueError,"偏离"):
            deploy.check(self.root)

    def test_invalid_codes_and_duplicate_domains_do_not_create_directories(self):
        for specs in (["../bad=x.example.test"], ["bad=*.example.test"],
                      ["gateway=x.test"],["a=x.test","b=X.TEST"],["a=x.test","a=y.test"]):
            with self.assertRaises(ValueError):
                deploy.create(self.root,specs)
            self.assertFalse(self.root.exists())

    def test_wrong_volume_missing_or_swapped_database_block_startup(self):
        east, west = self.base/"east", self.base/"west"
        a,b = "east:"+"a"*32,"west:"+"b"*32
        east.mkdir()
        west.mkdir()
        with self.assertRaises(ValueError):
            guard(east, a)
        (east/"orphan").touch()
        with self.assertRaises(ValueError):
            guard(east, a, True)
        (east/"orphan").unlink()
        for root, identity in ((east,a),(west,b)):
            guard(root,identity,True)
            with patch.dict(os.environ, {"ERP_DB":str(root/"erp.sqlite3"),"ERP_DEMO":"0",
                                         "ERP_ADMIN_PASSWORD":"test-initial-password"}):
                server.initialize()
            guard(root,identity)
        with self.assertRaisesRegex(ValueError,"数据卷所属"):
            guard(east,b,True)
        shutil.copyfile(west/"erp.sqlite3",east/"erp.sqlite3")
        with self.assertRaisesRegex(ValueError,"数据库所属"):
            guard(east,a)
        (east/"erp.sqlite3").unlink()
        with self.assertRaisesRegex(ValueError,"缺失"):
            guard(east,a,True)
