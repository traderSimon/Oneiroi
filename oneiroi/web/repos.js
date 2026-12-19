'use strict'
let repoDialog = null
const remotePending = (state) =>
  ['pending', 'cloning', 'watching', 'device', 'login'].includes(state)
const nativePicker = () =>
  location.pathname === '/' && window.webkit?.messageHandlers?.chooseRepository
const repoPaths = (p) => p.repositories?.map((r) => r.path) || p.repos || (p.repo ? [p.repo] : [])
function displayRepos(project) {
  const repos = project.repositories || []
  return `<div class="repo-path tags">
    ${
      repos.length
        ? `${icon('folder')}<span id="repoSources">${esc(
            repos
              .slice(0, 3)
              .map((r) => r.name)
              .join(' · ')
          )}${repos.length > 3 ? ` 等 ${repos.length} 个仓库` : ''}</span>
    ${btn('staff-browse', repos.length > 1 ? '跨仓检索' : '检索代码', 'text', '', 'search')}`
        : ''
    }
    ${window.OneiroiGit.entry()}
    ${btn('staff-manage', repos.length ? '管理仓库' : '添加仓库', 'text', 'project', repos.length ? '' : 'folder')}</div>`
}

const sourceCache = new Map()
async function showSources() {
  const target = $('#repoSources')
  if (!target) {
    return
  }
  const key = JSON.stringify([projectId, ...repoPaths(db.project)])
  let item = sourceCache.get(key)
  if (!item || Date.now() - item.at > 30000) {
    item = { at: Date.now(), response: api({ action: 'git_info', actor: 'human' }) }
    sourceCache.set(key, item)
  }
  try {
    const { repositories } = await item.response
    if (!target.isConnected) {
      return
    }
    const names = repositories.map((r) =>
      r.error
        ? `${r.repository} · 请检查仓库`
        : `${r.repository} · ${r.current === 'HEAD' ? '分离 HEAD' : r.current} · ${r.base.slice(0, 9)}`
    )
    target.title = names.join('\n')
    target.textContent =
      names.slice(0, 2).join('　') + (names.length > 2 ? ` 等 ${names.length} 个仓库` : '')
  } catch {
    sourceCache.delete(key)
  }
}
function manager(existing) {
  const input = existing ? db.project : draft,
    previous = repoPaths(input)
  const context = {
    existing,
    previous,
    jobs: previous.map((path) => ({
      state: 'ready',
      id: idForIntake(),
      local: path,
      name: basename(path)
    }))
  }
  repoDialog = context
  modal(
    '代码仓库',
    `<p>本机目录与远程 Git 地址均可，每行一个。远程仓库各自拉取一份到本机。</p>
    <textarea id="repo" rows="3" spellcheck="false" aria-label="Git 地址或本机路径" placeholder="https://github.com/owner/frontend.git&#10;git@github.com:owner/api.git&#10;~/Projects/shared"></textarea>
    <div class="repo-branch"><label for="repoBranch">远程分支</label><input id="repoBranch" type="text" maxlength="240" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="留空拉取默认分支，例如 main"></div>
    <small>只应用于这次添加的远程地址。不同分支可分批添加。本机目录沿用当前分支。</small>
    <div class="spread repo-controls">${nativePicker() ? btn('repo-local', '浏览本机…', 'quiet', '', 'folder') : '<small>支持 HTTPS 和 SSH</small>'}${btn('repo-add', '添加到列表', 'outline', '', 'plus')}</div>
    <div id="repoList" aria-live="polite"></div>
    <label class="option" id="repoOpt"><input id="allowCodeSearch" type="checkbox" ${input.allowCodeSearch ? 'checked' : ''}>允许本团队的 MCP 成员只读检索这些仓库</label>
    <small>开启后，检索到的文件名和代码片段可能进入已接入的模型。${existing ? '改变仓库范围会关闭分支开发和自主检索，已创建的分支仍保留。' : '默认只给 PM 仓库名和目录概览。可在「PM 权限」开启 Git 分支开发。'}</small>`,
    '保存仓库',
    async () => {
      if ($('#repo').value.trim()) {
        await addRepoLines()
      }
      if (context.jobs.some((j) => remotePending(j.state))) {
        return false
      }
      if (context.jobs.some((j) => j.state !== 'ready')) {
        $('#confirm').disabled = false
        throw new Error('请等待拉取完成，或移除尚未接入的仓库再保存。')
      }
      const repos = [...new Set(context.jobs.map((j) => j.local))]
      const allowCodeSearch = repos.length > 0 && $('#allowCodeSearch').checked
      if (existing) {
        const saved = await api({
          action: 'project_repos',
          actor: 'human',
          repos,
          previous,
          allowCodeSearch
        })
        if (
          (db.project.autonomy.sources || db.project.autonomy.branches) &&
          JSON.stringify(previous) !== JSON.stringify(saved.repositories.map((r) => r.path))
        ) {
          toast('仓库范围已变更。可在「模型与权限」重新开启分支开发或自主检索。')
        }
        db.project.repositories = saved.repositories
        db.project.allowCodeSearch = allowCodeSearch
      } else {
        if (JSON.stringify(previous) !== JSON.stringify(repos)) {
          draft.autonomy.branches = false
          draft.autonomy.sources = false
        }
        if (previous.some((path) => !repos.includes(path)) && draft.references.length) {
          draft.references = []
          toast('仓库范围已缩小，请重新选择要分享的代码')
        }
        draft.repos = repos
        draft.repo = repos[0] || ''
        draft.allowCodeSearch = allowCodeSearch
        if (!draft.title && repos.length === 1) {
          draft.title = basename(repos[0]).slice(0, 120)
        }
        renderIntake()
      }
    }
  )
  $('#dialog').classList.add('repo-modal')
  $('#dialog').addEventListener(
    'close',
    () => {
      if (context === repoDialog) {
        repoDialog = null
      }
      $('#dialog').classList.remove('repo-modal')
      for (const j of context.jobs) {
        if (j.url && remotePending(j.state)) {
          repoCommand(j, 'cancel', context).catch(() => {})
        }
      }
    },
    { once: true }
  )
  paintRepoList()
  $('#repo').focus()
}
function link(url, text) {
  return `<a class="repo-link" target="_blank" rel="noopener noreferrer" href="${esc(url)}">${text} ↗</a>`
}
function repoActions(j) {
  const act = (op, text, cls = 'text') => btn(`repo-${op}`, text, cls, j.id)
  if (j.state === 'ready') {
    return ''
  }
  if (j.state === 'device') {
    return `<div class="authorize">
    <p>只在 GitHub 官方页面输入下面的验证码。请核对申请方为 GitHub CLI，授权后自动继续拉取。</p>
    <div class="row"><code>${esc(j.code)}</code>${act('copy', '复制')}${link('https://github.com/login/device', '前往 GitHub 授权')}</div></div>`
  }
  if (remotePending(j.state)) {
    return act('cancel', '停止')
  }
  if (!j.url || !j.page) {
    return ''
  }
  let options = act('retry', '重试', 'outline')
  if (j.github && j.ssh) {
    options += act('https', '改用 HTTPS')
  }
  if (j.state === 'auth' || j.state === 'host') {
    if (j.canLogin) {
      options += act('login', '登录 GitHub 并重试', 'primary')
    }
    if (j.ssh && j.github) {
      options += link('https://github.com/settings/keys', '管理 SSH 公钥')
    }
    if (j.state === 'host' && j.github) {
      options += link(
        'https://docs.github.com/en/authentication/connecting-to-github-with-ssh/githubs-ssh-key-fingerprints',
        '核对指纹'
      )
    }
    if (!j.canLogin && j.github) {
      options += link('https://cli.github.com/', '安装 GitHub CLI')
    }
    options += link(j.page, '查看仓库权限') + act('watch', '等待授权并自动重试')
  }
  const notice =
    j.canLogin && ['auth', 'host'].includes(j.state)
      ? '<small>登录将通过 GitHub CLI 使用 HTTPS，权限以官方授权页为准，可能覆盖账号下多个仓库。若账号本身无权访问，请联系管理员。</small>'
      : ''
  return `<div class="authorize"><div class="tags">${options}</div>${notice}</div>`
}
function paintRepoList() {
  if (!repoDialog || !$('#repoList')) {
    return
  }
  $('#repoList').innerHTML = repoDialog.jobs
    .map(
      (j) => `<div class="source-row ${j.state}">
    <div class="row">${icon(j.state === 'ready' ? 'done' : remotePending(j.state) ? 'clock' : 'info')}
      <div class="grow"><b>${esc(j.name || '检查地址')}</b> ${j.current || j.branch ? `<small class="branch-caption">${esc(j.current || j.branch)} ${esc(j.base?.slice(0, 9))}</small>` : ''}<small class="repo-status" title="${esc(j.state === 'ready' ? j.local : j.host || '')}">${esc(j.state === 'ready' ? j.page || j.local : j.message)}</small></div>
      ${j.state === 'ready' ? btn('repo-path', '<span class="sr">复制本机路径</span>', 'quiet', j.id, 'paper') : ''}
      ${btn('repo-remove', '<span class="sr">移除仓库</span>', 'quiet', j.id, 'close')}</div>
      ${repoActions(j)}</div>`
    )
    .join('')
  const loading = repoDialog.jobs.some((j) => remotePending(j.state))
  $('#confirm').disabled = loading
  $('#confirm').textContent = loading ? '正在连接…' : '保存仓库'
}
async function repoCommand(j, op, context = repoDialog) {
  const version = (j.request || 0) + 1
  j.request = version
  if (op !== 'read' && op !== 'cancel') {
    j.state = 'pending'
    j.message = '正在连接…'
    paintRepoList()
  }
  try {
    const { repository } = await api({
      action: 'import_git',
      actor: 'human',
      op,
      id: j.id,
      ...(op === 'start' ? { url: j.url, branch: j.branch } : {})
    })
    if (!context || context !== repoDialog || !context.jobs.includes(j) || j.request !== version) {
      return
    }
    const changed = repository.rev !== j.rev || j.state !== repository.state
    Object.assign(j, repository)
    if (changed) {
      paintRepoList()
    }
    if (remotePending(j.state)) {
      setTimeout(() => {
        if (repoDialog === context && context.jobs.includes(j) && j.request === version) {
          repoCommand(j, 'read', context)
        }
      }, 850)
    }
  } catch (e) {
    if (context !== repoDialog || j.request !== version) {
      return
    }
    if (op === 'read' && /Failed to fetch|Load failed|NetworkError/i.test(e.message)) {
      j.message = '本机连接暂时中断，正在重试'
      setTimeout(() => {
        if (context === repoDialog && context.jobs.includes(j) && j.request === version) {
          repoCommand(j, 'read', context)
        }
      }, 2500)
    } else {
      j.state = 'failed'
      j.message = noteError(e)
    }
    paintRepoList()
  }
}
async function addLocal(path) {
  const context = repoDialog
  if (!context || context.jobs.some((j) => j.local === path)) {
    return
  }
  const row = {
    id: idForIntake(),
    state: 'pending',
    local: path,
    name: basename(path),
    message: '检查 Git 仓库…'
  }
  context.jobs.push(row)
  paintRepoList()
  try {
    const { repo, current, base } = await api({
      action: 'inspect_local',
      actor: 'human',
      repo: path
    })
    row.local = repo
    row.current = current
    row.base = base
    row.state = 'ready'
  } catch (e) {
    row.state = 'failed'
    row.message = noteError(e)
  }
  if (context === repoDialog) {
    paintRepoList()
  }
}
async function addRepoLines() {
  if (!repoDialog) {
    return
  }
  const lines = [
    ...new Set(
      $('#repo')
        .value.split(/\r?\n/)
        .map((s) => s.trim())
        .filter(Boolean)
    )
  ]
  if (!lines.length) {
    $('#repo').focus()
    return
  }
  if (lines.length + repoDialog.jobs.length > 32) {
    throw new Error('一个团队最多连接 32 个仓库')
  }
  const branch = $('#repoBranch').value.trim()
  $('#repoBranch').value = ''
  $('#repo').value = ''
  $('#err').hidden = true
  const local = []
  for (const line of lines) {
    if (/^(?:[a-z]+:\/\/|[^/\\\s]+@[^/\\\s]+:)/i.test(line)) {
      if (repoDialog.jobs.some((j) => j.url === line && (j.branch || '') === branch)) {
        continue
      }
      const j = {
        id: idForIntake(),
        url: line,
        branch,
        state: 'pending',
        name: 'Git 仓库',
        message: '正在核对地址'
      }
      repoDialog.jobs.push(j)
      repoCommand(j, 'start')
    } else {
      local.push(addLocal(line))
    }
  }
  await Promise.all(local)
}
async function manageAction(a, id) {
  if (!repoDialog) {
    return
  }
  if (a === 'repo-local') {
    nativePicker()?.postMessage('open')
    return
  }
  if (a === 'repo-add') {
    return addRepoLines()
  }
  const j = repoDialog.jobs.find((x) => x.id === id)
  if (!j) {
    return
  }
  if (a === 'repo-remove') {
    repoDialog.jobs = repoDialog.jobs.filter((x) => x !== j)
    if (remotePending(j.state) && j.url) {
      repoCommand(j, 'cancel')
    }
    paintRepoList()
    return
  }
  if (a === 'repo-path') {
    await navigator.clipboard.writeText(j.local)
    toast('仓库路径已复制')
    return
  }
  if (a === 'repo-copy') {
    await navigator.clipboard.writeText(j.code)
    toast('已复制一次性验证码')
    return
  }
  return repoCommand(j, a.slice(5))
}

window.OneiroiRepos = Object.freeze({
  manageAction,
  addLocal,
  displayRepos,
  showSources,
  manager,
  repoPaths,
  active: () => !!repoDialog
})
