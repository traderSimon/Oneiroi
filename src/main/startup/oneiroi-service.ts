/** Start the bundled Oneiroi project service, never a script in the current project. */
import { spawn } from 'node:child_process'
import { delimiter, isAbsolute, join } from 'node:path'

export function oneiroiServiceCommand(
  appPath: string,
  packagedResources: string | null,
  env: NodeJS.ProcessEnv = process.env,
  platform: NodeJS.Platform = process.platform
): { executable: string; args: string[]; cwd: string; env: NodeJS.ProcessEnv } {
  // The service and its web assets must live outside app.asar for Python.
  const cwd = join(packagedResources ?? appPath, 'oneiroi')
  const override = env.ONEIROI_PYTHON?.trim()
  if (override && !isAbsolute(override)) {
    throw new Error('ONEIROI_PYTHON must be an absolute path')
  }
  // Do not forward Electron, Git, shell or provider credentials to the server.
  const childEnv: NodeJS.ProcessEnv = {}
  for (const key of [
    'HOME', 'USERPROFILE', 'SystemRoot', 'APPDATA', 'LOCALAPPDATA', 'LANG', 'LC_ALL',
    'TMPDIR', 'TEMP', 'TMP', 'SSL_CERT_FILE', 'SSL_CERT_DIR', 'HTTPS_PROXY', 'HTTP_PROXY',
    'NO_PROXY', 'ONEIROI_HOME', 'ONEIROI_TOKEN', 'CODEX_HOME', 'CLAUDE_CONFIG_DIR'
  ]) {
    if (env[key] !== undefined) {
      childEnv[key] = env[key]
    }
  }
  const searchPath = (env.PATH ?? env.Path ?? '').split(delimiter).filter(isAbsolute)
  if (platform === 'darwin') {
    // Finder can put the old Command Line Tools interpreter before installed Python 3.
    searchPath.unshift('/Library/Frameworks/Python.framework/Versions/Current/bin', '/opt/homebrew/bin', '/usr/local/bin')
  }
  childEnv.PATH = searchPath.join(delimiter)
  return {
    executable: override || (platform === 'win32' ? 'python.exe' : 'python3'),
    // Ignore Python environment overrides and user site packages, but allow sibling imports.
    args: ['-E', '-s', '-B', '-X', 'utf8', join(cwd, 'app.py'), '--native'],
    cwd,
    env: childEnv
  }
}

export function startOneiroiService(appPath: string, packagedResources: string | null): () => void {
  try {
    const { executable, args, cwd, env } = oneiroiServiceCommand(appPath, packagedResources)
    const child = spawn(executable, args, {
      cwd,
      env,
      shell: false,
      windowsHide: true,
      stdio: 'ignore'
    })
    let live = true
    child.on('error', (error) => {
      live = false
      console.warn('[Oneiroi] Cannot start the local team service. Check Python 3.10+.', error.message)
    })
    child.once('exit', (code) => {
      if (live && code !== 0) {
        console.warn('[Oneiroi] Team service stopped. Check Python 3.10+ and port 19827.', code)
      }
      live = false
    })
    child.unref()
    // A duplicate invocation exits immediately. Never kill by port, pid file or process name.
    return () => {
      if (live && !child.killed && child.exitCode === null && child.signalCode === null) {
        live = false
        child.kill('SIGTERM')
      }
    }
  } catch (error) {
    console.warn('[Oneiroi] Team service unavailable.', error)
    return () => {}
  }
}
