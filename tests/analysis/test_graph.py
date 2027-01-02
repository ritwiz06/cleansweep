from cleansweep.analysis import build_graph


def write(tmp_path, files):
    for name, text in files.items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return build_graph(str(tmp_path))


def test_toy_repo_dead_code_and_traps(toy_repo):
    g = build_graph(toy_repo)
    assert not g.is_reachable("shopcart/utils.py::format_money_v2")
    assert g.dynamic_risk("shopcart/commands.py::cmd_export")
    assert g.callers("shopcart/cart.py::compute_total") == ["shopcart/cart.py::Cart.checkout"]
    assert not g.imported_by.get("shopcart/pricing_old.py")


def test_relative_imports_methods_and_decorators(tmp_path):
    g = write(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/a.py": "from .b import helper\n\nclass C:\n    def run(self):\n"
            "        return self.step()\n\n    def step(self):\n        return helper()\n",
            "pkg/b.py": "def helper():\n    return 1\n\n@register\ndef plugin():\n    pass\n",
            "tests/test_a.py": (
                "from pkg.a import C\n\ndef test_run():\n    assert C().run() == 1\n"
            ),
        },
    )
    assert g.is_reachable("pkg/b.py::helper")
    assert "pkg/a.py::C.step" in g.callees("pkg/a.py::C.run")
    assert g.is_reachable("pkg/b.py::plugin")  # decorated => entry point
    assert g.dynamic_risk("pkg/b.py::plugin")
    assert {u.kind for u in g.units()} == {"file", "class", "function"}


def test_framework_callbacks_follow_bases_to_the_framework(tmp_path):
    g = write(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/base.py": "from textual.screen import Screen\n\nclass Base(Screen[None]):\n"
            "    pass\n",
            "app/ui.py": "import textual.app\nfrom .base import Base\n\n"
            "class Welcome(Base):\n    def compose(self):\n        pass\n\n"
            "    def on_mount(self):\n        pass\n\n    def helper(self):\n        pass\n\n"
            "class Main(textual.app.App):\n    def action_quit(self):\n        pass\n\n"
            "class Plain:\n    def on_mount(self):\n        pass\n\n"
            "class Err(ValueError):\n    def compose(self):\n        pass\n",
            "app/web.py": "from django.views.generic import ListView\nimport click\n"
            "from _pytest.nodes import Item\n\n"
            "class Books(ListView):\n    def get_queryset(self):\n        pass\n\n"
            "class Cli(click.Command):\n    def invoke(self, ctx):\n        pass\n\n"
            "class YamlItem(Item):\n    def runtest(self):\n        pass\n",
        },
    )
    found = {
        k: g.framework_callback(f"app/{k}")
        for k in (
            "ui.py::Welcome.compose",
            "ui.py::Welcome.on_mount",
            "ui.py::Welcome.helper",
            "ui.py::Main.action_quit",
            "ui.py::Plain.on_mount",
            "ui.py::Err.compose",
            "web.py::Books.get_queryset",
            "web.py::Cli.invoke",
            "web.py::YamlItem.runtest",
        )
    }
    assert found == {
        "ui.py::Welcome.compose": "textual",  # through the project's own Base(Screen[None])
        "ui.py::Welcome.on_mount": "textual",
        "ui.py::Welcome.helper": None,  # not a Textual callback name
        "ui.py::Main.action_quit": "textual",
        "ui.py::Plain.on_mount": None,  # no framework base
        "ui.py::Err.compose": None,  # a standard-library base
        "web.py::Books.get_queryset": "django",
        "web.py::Cli.invoke": "click",
        "web.py::YamlItem.runtest": "pytest",
    }


def test_standard_library_and_ml_base_classes_have_callbacks_too(tmp_path):
    g = write(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/m.py": "from http.server import BaseHTTPRequestHandler\nimport ast as a\n"
            "import torch.nn as nn\nimport pytorch_lightning as pl\n"
            "from hatchling.builders.hooks.plugin.interface import BuildHookInterface\n\n"
            "class H(BaseHTTPRequestHandler):\n    def do_POST(self):\n        pass\n\n"
            "    def log_message(self, *args):\n        pass\n\n"
            "    def helper(self):\n        pass\n\n"
            "class V(a.NodeVisitor):\n    def visit_Name(self, node):\n        pass\n\n"
            "class M(nn.Module):\n    def forward(self, x):\n        pass\n\n"
            "class L(pl.LightningModule):\n    def training_step(self, batch, i):\n        pass\n\n"
            "class Hook(BuildHookInterface):\n    def initialize(self, version, data):\n"
            "        pass\n",
        },
    )
    names = ("H.do_POST", "H.log_message", "H.helper", "V.visit_Name", "M.forward")
    names += ("L.training_step", "Hook.initialize")
    assert {n: g.framework_callback(f"pkg/m.py::{n}") for n in names} == {
        "H.do_POST": "http.server",
        "H.log_message": "http.server",
        "H.helper": None,
        "V.visit_Name": "ast.NodeVisitor",
        "M.forward": "torch",
        "L.training_step": "lightning",
        "Hook.initialize": "hatchling",
    }


SRC_LAYOUT = {
    "src/shop/__init__.py": "",
    "src/shop/base.py": "from textual.widgets import Tree\n\n\nclass ShopTree(Tree):\n    pass\n",
    "src/shop/browser.py": (
        "from shop.base import ShopTree\n\n\n"
        "class Browser(ShopTree):\n    def action_copy(self):\n        pass\n"
    ),
    "src/shop/prices.py": "def total(xs):\n    return sum(xs)\n",
    "tests/test_shop.py": (
        "from shop.prices import total\n\n\ndef test_total():\n    assert total([1]) == 1\n"
    ),
}


def project(root, files: dict[str, str]):
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return build_graph(str(root))


def test_src_layout_links_files_by_their_import_name(tmp_path):
    g = project(tmp_path, SRC_LAYOUT)
    assert "tests/test_shop.py::test_total" in g.callers("src/shop/prices.py::total")
    assert g.is_reachable("src/shop/prices.py::total")
    assert g.framework_callback("src/shop/browser.py::Browser.action_copy") == "textual"
    assert g.import_name("src/shop/prices.py") == "shop.prices"


def test_a_package_named_src_keeps_its_name(tmp_path):
    files = {
        k.replace("src/shop/", "src/"): v.replace("shop.", "src.") for k, v in SRC_LAYOUT.items()
    }
    g = project(tmp_path, files)
    assert g.import_name("src/prices.py") == "src.prices"
    assert "tests/test_shop.py::test_total" in g.callers("src/prices.py::total")


def test_project_below_a_plain_folder_and_a_shared_short_name(tmp_path):
    g = project(
        tmp_path,
        {
            "backend/app/__init__.py": "",
            "backend/app/util.py": "def slug(s):\n    return s\n",
            "backend/app/main.py": "from app.util import slug\n\nprint(slug('a'))\n",
            "one/helpers.py": "def f():\n    return 1\n",
            "two/helpers.py": "def f():\n    return 2\n",
            "one/run.py": "from helpers import f\n\nprint(f())\n",
        },
    )
    assert "backend/app/main.py" in g.callers("backend/app/util.py::slug")
    assert g.callers("one/helpers.py::f") == []  # two files could be "helpers"
