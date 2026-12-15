"""Check the CLI starts fresh workers even when fork was selected earlier."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest


class MainMultiprocessingTests(unittest.TestCase):
    def test_cli_initializes_spawn_workers(self):
        repo = Path(__file__).resolve().parents[1]
        script = textwrap.dedent('''\
            import multiprocessing as mp
            from concurrent.futures import ProcessPoolExecutor
            import sys
            import main

            if __name__ == "__main__":
                if "fork" in mp.get_all_start_methods():
                    mp.set_start_method("fork", force=True)
                sys.argv = ["main.py", "--help"]
                try:
                    main.main()
                except SystemExit as exc:
                    assert exc.code == 0
                else:
                    raise AssertionError("--help did not exit")
                with ProcessPoolExecutor(max_workers=2) as pool:
                    methods = list(pool.map(mp.get_start_method, [False, False]))
                assert methods == ["spawn", "spawn"], methods
                print("SPAWN_WORKERS_OK")
        ''')
        env = dict(os.environ)
        env['PYTHONPATH'] = str(repo) + os.pathsep + env.get('PYTHONPATH', '')
        with tempfile.TemporaryDirectory() as folder:
            probe = Path(folder) / 'spawn_probe.py'
            probe.write_text(script)
            result = subprocess.run([sys.executable, str(probe)], cwd=repo,
                                    env=env, capture_output=True, text=True,
                                    timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('SPAWN_WORKERS_OK', result.stdout)


if __name__ == '__main__':
    unittest.main()
