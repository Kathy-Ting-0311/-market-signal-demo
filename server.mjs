// Keep npm start as the production-build entry point.
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';

if (!existsSync('dist/index.html')) {
  console.error('Run npm run build before npm start.');
  process.exit(1);
}
const python = process.env.TAVRENIQ_PYTHON ?? (existsSync('.venv/bin/python') ? '.venv/bin/python' : 'python3');
const child = spawn(python, ['-m', 'backend', 'serve'], { stdio: 'inherit' });
for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => child.kill(signal));
child.once('error', (error) => { console.error(error.message); process.exitCode = 1; });
child.once('exit', (code) => { process.exitCode = code ?? 0; });
