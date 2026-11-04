import check_frontend_text as check
from conftest import run

PAGE = '''import { Component } from '@angular/core';

@Component({
  selector: 'corral-probe',
  template: `%s`,
})
export class ProbeComponent {}
'''


def _page(repo, template):
    path = repo / "frontend" / "src" / "app" / "probe.component.ts"
    path.write_text(PAGE % template)
    return path


def test_the_real_tree_passes(repo):
    assert run(check, repo) == 0


def test_a_word_in_a_text_node_is_reported(repo, capsys):
    _page(repo, "<p>{{ t().a.b }} Guardar cambios</p>")
    assert run(check, repo) == 1
    assert "text `Guardar cambios`" in capsys.readouterr().err


def test_a_word_inside_control_flow_is_reported(repo, capsys):
    _page(repo, "@if (busy()) { <span>Loading</span> } @else { {{ t().a.b }} }")
    assert run(check, repo) == 1
    assert "text `Loading`" in capsys.readouterr().err


def test_a_static_label_is_reported(repo, capsys):
    _page(repo, '<input placeholder="Buscar instancia" /><button aria-label="Close"></button>')
    assert run(check, repo) == 1
    err = capsys.readouterr().err
    assert 'static placeholder="Buscar instancia"' in err and 'static aria-label="Close"' in err


def test_messages_symbols_and_machine_text_pass(repo):
    _page(repo, (
        '<p>{{ t().a.b }} · 42 % ⚠ CPU</p>'
        '@for (x of xs(); track x) { <span>{{ x }}</span> } @empty { — }'
        '<code>desk</code><span translate="no">Secure Boot</span>'
        '<span class="font-mono text-small">environment.{{ k }}</span>'
        '<span>boot.autostart</span><input [placeholder]="t().a.c" placeholder="/etc/hosts" />'
    ))
    assert run(check, repo) == 0
