import check_frontend_styles as check
from conftest import run

PAGE = '''import { Component } from '@angular/core';

@Component({
  selector: 'corral-probe',
  template: `<p class="%s">x</p>`,
})
export class ProbeComponent {}
'''


def _page(repo, classes=None, raw=None):
    path = repo / "frontend" / "src" / "app" / "probe.component.ts"
    path.write_text(raw if raw is not None else PAGE % classes)
    return path


def test_the_real_tree_passes(repo):
    assert run(check, repo) == 0


def test_a_stock_colour_is_reported(repo, capsys):
    _page(repo, "bg-indigo-600 text-white")
    assert run(check, repo) == 1
    err = capsys.readouterr().err
    assert "`bg-indigo-600`" in err and "`text-white`" in err


def test_a_token_that_does_not_exist_is_reported(repo, capsys):
    _page(repo, "border-subtle rounded-pill text-sm")
    assert run(check, repo) == 1
    err = capsys.readouterr().err
    assert "colour `subtle`" in err and "radius `pill`" in err and "stock font size" in err


def test_tokens_pass(repo):
    _page(repo, "bg-accent-soft text-unknown rounded-panel shadow-raised text-metric")
    assert run(check, repo) == 0


def test_component_styles_are_reported(repo, capsys):
    _page(repo, raw=PAGE.replace("template:", "styles: [':host { display: block }'],\n  template:")
          % "text-ink")
    (repo / "frontend" / "src" / "app" / "probe.component.css").write_text("p {}")
    assert run(check, repo) == 1
    err = capsys.readouterr().err
    assert "component styles in the decorator" in err and "a component stylesheet" in err


def test_a_static_style_attribute_is_reported(repo, capsys):
    _page(repo, raw=PAGE.replace('<p class="%s">', '<p style="color: red">'))
    assert run(check, repo) == 1
    assert "a static style attribute" in capsys.readouterr().err
