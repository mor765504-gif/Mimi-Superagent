"""Read-only release views; native confirmation invokes actual Hermes list/view.

FilesystemDiscovery is useful for fixture/package readback only. Production uses
HermesDiscovery and can only return ok after the target's actual search config
selects and reads the exact emitted SKILL.md (preprocess disabled).
"""
import json
import os
from pathlib import Path
import subprocess
import sys
from .skills import identifier


class NativeDiscoveryEnvironmentError(ValueError):
    """Target discovery could not be observed; this is not a content mismatch."""
    CODES = frozenset(('target_home_untraversable', 'target_config_unreadable',
        'native_discovery_timeout', 'native_discovery_unavailable', 'native_skill_setup_unavailable'))

    def __init__(self, code):
        self.code = code if code in self.CODES else 'native_discovery_unavailable'
        super().__init__(self.code)


class FilesystemDiscovery:
    def __init__(self, root, homes):
        self.root=Path(root);self.homes={identifier(k):Path(v) for k,v in homes.items()}

    def shadowed(self, profile, skill_id):
        identifier(profile);identifier(skill_id)
        return any((self.homes[profile]/'skills').rglob(skill_id+'/SKILL.md'))

    def reload_view(self, profile, skill_id):
        identifier(profile);identifier(skill_id)
        view=self.root/profile/'view'/skill_id
        if not view.exists(): return None
        data=json.loads((view/'manifest.json').read_text())
        return {key:data[key] for key in ('version','content_hash')}


class HermesDiscovery(FilesystemDiscovery):
    def __init__(self, root, homes, *, python, hermes_source, release_source=None):
        super().__init__(root,homes)
        self.python=str(python);self.hermes_source=str(hermes_source)
        self.release_source=str(release_source or Path(__file__).resolve().parents[2])

    def _probe(self, profile, skill):
        identifier(profile); identifier(skill)
        home = self.homes[profile]
        try:
            traversable = os.access(home, os.X_OK) and home.is_dir()
        except OSError:
            traversable = False
        if not traversable:
            raise NativeDiscoveryEnvironmentError('target_home_untraversable')
        config = home / 'config.yaml'
        try:
            readable = os.access(config, os.R_OK) and config.is_file()
        except OSError:
            readable = False
        if not readable:
            raise NativeDiscoveryEnvironmentError('target_config_unreadable')
        # Explicit target home; no Core keys, .env, model transport, shell or cwd projects.
        env={'PATH':'/usr/bin:/bin','HERMES_HOME':str(self.homes[profile]),
             'HOME':str(self.homes[profile].parent),'PYTHONDONTWRITEBYTECODE':'1',
             'PYTHONPATH':os.pathsep.join([self.hermes_source,self.release_source,self.release_source+'/core'])}
        try:
            result=subprocess.run([self.python,'-B','-m','adapters.secretary_school.discovery','--probe',skill],
                env=env,cwd='/',capture_output=True,text=True,timeout=30)
        except subprocess.TimeoutExpired:
            raise NativeDiscoveryEnvironmentError('native_discovery_timeout') from None
        except (OSError, UnicodeError):
            raise NativeDiscoveryEnvironmentError('native_discovery_unavailable') from None
        if result.returncode!=0 or len(result.stdout)>512000:
            raise NativeDiscoveryEnvironmentError('native_discovery_unavailable')
        try:
            probe=json.loads(result.stdout)
        except ValueError:
            raise NativeDiscoveryEnvironmentError('native_discovery_unavailable') from None
        if (not isinstance(probe, dict) or probe.get('success') is not True or
                type(probe.get('listed')) is not bool):
            raise NativeDiscoveryEnvironmentError('native_discovery_unavailable')
        if probe.get('listed') and 'content' in probe and (probe.get('setup_needed') is not False or
                                    probe.get('readiness_status') != 'available'):
            raise NativeDiscoveryEnvironmentError('native_skill_setup_unavailable')
        return probe

    def shadowed(self, profile, skill_id):
        if super().shadowed(profile,skill_id):return True
        probe=self._probe(profile,skill_id)
        if not probe['listed']:return False
        view=self.root/profile/'view'/skill_id
        return (not view.exists() or probe.get('content')!=(view/'SKILL.md').read_text() or
                Path(probe.get('source_path','')).resolve()!=(view/'SKILL.md').resolve())

    def reload_view(self, profile, skill_id):
        expected=super().reload_view(profile,skill_id)
        probe=self._probe(profile,skill_id)
        if expected is None:
            if probe['listed']:raise ValueError('native_skill_still_visible')
            return None
        view=self.root/profile/'view'/skill_id
        if (not probe['listed'] or probe.get('content')!=(view/'SKILL.md').read_text() or
                Path(probe.get('source_path','')).resolve()!=(view/'SKILL.md').resolve()):
            raise ValueError('native_skill_readback_mismatch')
        return expected


def main():
    try:
        if len(sys.argv)!=3 or sys.argv[1]!='--probe':raise ValueError()
        name=identifier(sys.argv[2])
        # This child discovers canonical school publications, whose frontmatter
        # declares no secrets. Never load another profile's credentials into Core.
        # Keep native plugin discovery, disabled/shadow checks and source selection.
        import dotenv
        import dotenv.main
        dotenv.load_dotenv=lambda *a,**k:False
        dotenv.main.load_dotenv=dotenv.load_dotenv
        from tools import skills_tool
        original_readiness=skills_tool._skill_readiness
        def secret_free_readiness(frontmatter, skill_name):
            if (skills_tool._get_required_environment_variables(frontmatter) or
                    frontmatter.get('required_credential_files')):
                raise ValueError('secret_bearing_skill_requires_target_side_validation')
            # No requirements => an empty snapshot is complete, not a fabricated
            # readiness credential. All other native readiness logic still runs.
            from unittest.mock import patch
            with patch.object(skills_tool,'load_env',return_value={}):
                return original_readiness(frontmatter,skill_name)
        skills_tool._skill_readiness=secret_free_readiness
        listing=json.loads(skills_tool.skills_list())
        if listing.get('success') is not True:raise ValueError()
        matches=[s for s in listing['skills'] if s['name']==name]
        if len(matches)>1:raise ValueError()
        data={'success':True,'listed':bool(matches),'names':[s['name'] for s in listing['skills']]}
        if matches:
            view=json.loads(skills_tool.skill_view(name,preprocess=False))
            data['readiness_status']=view.get('readiness_status')
            data['setup_needed']=view.get('setup_needed')
            if view.get('success') is True and isinstance(view.get('content'),str):
                data['content']=view['content']
                data['source_path']=view.get('_source_path')
            else:
                data['view_available']=False
        print(json.dumps(data,ensure_ascii=False));return 0
    except Exception:
        print('{"success":false}');return 1

if __name__=='__main__':raise SystemExit(main())
