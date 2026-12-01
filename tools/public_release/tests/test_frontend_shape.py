"""Display-profile export regressions for legacy and incremental frontend forms."""
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location(
    'frontend_rules_shape', ROOT / 'tools/public_release/frontend_rules.py')
rules = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rules)

ROOT_BINDING = '${esc(seat("run")?.name||"")}'
LEGACY_GREETING = "const ms=THREADS[view]||[]; let h=view==='mimi'?`<div class=\"hero\">${dango('idle',104,96)}<b>你好，PRIVATE_DISPLAY</b><span></span></div>`:'', last=null;"
CURRENT_GREETING = """ const ms=THREADS[view]||[];
 if(view==='a2'&&!ms.some(m=>!m.stamp)){ thread.innerHTML=libraryEmptyHTML(); syncHelperModeBarVisibility(); applyCalm(); return; }
 if(!ctx.fixture&&ctx.genuiFlags?.incremental_rendering&&ms.every(m=>m.presentation_key||m.local_key)){reconcileThreadMessages(ms);return;}
 let h=view==='mimi'?`<div class="hero">${heroGreeting()}</div>`:'', last=null;"""
NATIVE_GREETING = """else if(!hero){const welcome=doc.createElement('div');welcome.className='hero';welcome.innerHTML=`<b>秘秘</b><span></span>`;thread.append(welcome);}"""


def fixture(current):
    data = '\n'.join('const ' + name + ' = ["PRIVATE_' + name + '"];'
                     for name in rules.neutral_templates())
    root = ROOT_BINDING if current else 'PRIVATE_DISPLAY'
    return (data + "\nconst SEATS=[{id:'run',name:'PRIVATE_DISPLAY'}];\n"
            + 'const org=`<div class="oroot">${youSvg(30)}<span><b>'
            + root + '</b></span></div>`;\n'
            + (CURRENT_GREETING + '\n' + NATIVE_GREETING if current else LEGACY_GREETING))


class FrontendDisplayShapeTests(unittest.TestCase):
    def transform(self, text):
        return rules.transform('web/shell/prototype.js', text)

    def test_legacy_personal_labels_and_fixtures_are_synthetic(self):
        output = self.transform(fixture(False))
        self.assertNotIn('PRIVATE_', output)
        self.assertIn("{id:'run',name:'演示用户'}", output)
        self.assertIn('<span><b>演示用户</b>', output)
        self.assertIn('<b>你好，演示用户</b>', output)
        for name, value in rules.neutral_templates().items():
            literal = output.split('const ' + name + ' = ', 1)[1]
            self.assertEqual(json.JSONDecoder().raw_decode(literal)[0], value)

    def test_current_binding_and_both_render_paths_are_preserved(self):
        output = self.transform(fixture(True))
        self.assertNotIn('PRIVATE_', output)
        self.assertIn(ROOT_BINDING, output)
        self.assertIn(CURRENT_GREETING, output)
        self.assertIn(NATIVE_GREETING, output)
        self.assertNotIn('你好，演示用户', output)
        program = """import assert from 'node:assert/strict';
const esc = value => String(value).replaceAll('<', '&lt;');
let name = '演示用户';
const seat = id => id === 'run' ? {name} : null;
const render = () => `""" + ROOT_BINDING + """`;
assert.equal(render(), '演示用户');
name = '<runtime identity>';
assert.equal(render(), '&lt;runtime identity>');
"""
        subprocess.run(['node', '--input-type=module'], input=program,
                       text=True, check=True, capture_output=True)

    def test_current_source_changes_only_audited_data_literals(self):
        source = (ROOT / 'frontend/web/shell/prototype.js').read_text()
        expected = source
        for name, value in rules.neutral_templates().items():
            expected = rules._replace_const(expected, name, value)
        expected, count = re.subn(r"(\{id:'run',name:')[^']+(')",
                                  r'\1演示用户\2', expected)
        self.assertEqual(count, 1)
        output = self.transform(source)
        self.assertEqual(output, expected)
        self.assertIn('threadScroll.beforeChange();', output)
        self.assertIn('threadScroll.changed();', output)
        self.assertIn('nativeMessageNodes.get(key)', output)
        self.assertIn('if(node.data!==value)node.data=value;', output)
        subprocess.run(['node', '--input-type=module', '--check'],
                       input=output, text=True, check=True, capture_output=True)

    def test_unknown_missing_duplicate_and_mixed_shapes_fail_closed(self):
        source = fixture(True)
        unknown = (
            source.replace(ROOT_BINDING, '${privateIdentity.name}'),
            source.replace(ROOT_BINDING, '${esc(seat("other")?.name||"")}'),
            source.replace("${heroGreeting()}", "${dango('idle',104,96)}<b>${esc(L('PRIVATE_DISPLAY','Mimi'))}</b><span></span>"),
            source.replace('<b>秘秘</b>', '<b>PRIVATE_DISPLAY</b>'),
            source.replace('reconcileThreadMessages(ms);return;', 'renderOther(ms);return;'),
            source.replace(NATIVE_GREETING, ''),
            source + '\n' + NATIVE_GREETING,
            source + '\n' + CURRENT_GREETING,
            source + '\n' + LEGACY_GREETING,
            source.replace('class="oroot"', 'class="unknown-root"'),
            source + '\nconst extra=`<div class="oroot">${youSvg(30)}<span><b>OTHER</b>`;',
            fixture(False).replace('你好，PRIVATE_DISPLAY', '${privateIdentity.name}'),
        )
        for text in unknown:
            with self.subTest(text=text[-100:]), self.assertRaisesRegex(
                    ValueError, '^frontend-display-profile-shape-changed$'):
                self.transform(text)


if __name__ == '__main__':
    unittest.main()
