'use strict'

paths.branch =
  'M6 3v12m3 3a3 3 0 1 1-6 0 3 3 0 1 1 6 0Zm12-12a3 3 0 1 1-6 0 3 3 0 1 1 6 0Zm-3 3c0 5-8 3-10 7'
window.OneiroiGit = (() => {
  const enabled = () => db.project.autonomy.branches && db.project.repositories.length > 0
  const notice =
    '仅用于可信仓库。团队可将已提交的源码发给 Codex，在独立副本中改代码、运行离线测试，并在关联仓库创建本地分支。不切换当前分支，不自动合入或推送。'
  const short = (s) => esc(s?.slice(0, 10))
  const history = () =>
    db.topics
      .flatMap((t) =>
        [t, ...t.archive].flatMap((version) =>
          version.tasks.flatMap((task) =>
            (task.attempts || []).flatMap((a) =>
              (a.git?.commits || []).map((row) => ({ t, task, a, row }))
            )
          )
        )
      )
      .sort((x, y) => y.a.started.localeCompare(x.a.started))

  function entry() {
    if (!db.project.repositories.length) {
      return ''
    }
    const count = history().length
    return btn(
      'git-hub',
      enabled()
        ? `本地分支${count ? ` · ${count}` : ''}`
        : count
          ? `分支记录 · ${count}`
          : '开启分支开发',
      'text',
      '',
      'branch'
    )
  }

  function commit(row, a) {
    return `<div class="git-record">
      <div class="spread"><strong>${esc(row.repository)}　<code>${short(row.commit)}</code></strong>
        <div class="tags">${btn('git-diff', '查看改动', 'text', `${a.id}/${row.repoId}`)}${btn('git-copy', '复制分支名', 'text', row.branch)}</div></div>
      <code class="git-ref">${icon('branch')}${esc(row.branch)}</code>
      <small>${row.files.length} 个文件 · 起点 ${short(row.start)} · ${row.integration ? '联调合并提交' : '本机提交'}</small>
    </div>`
  }

  function proof(a, running) {
    const git = a.git
    const stage =
      running && a.state === 'working' && a.branch
        ? `<small>${esc(a.stage)}</small><code class="git-ref">${icon('branch')}${esc(a.branch)}</code>`
        : ''
    if (!git) {
      return stage
    }
    const tests = git.checks
      .map((test) => {
        const ok = test.exit === 0 && !test.empty && !test.invalid
        const auxiliary = test.supplemental || test.syntaxOnly || test.testRun === false
        const state = ok
          ? auxiliary
            ? '仅辅助检查'
            : '退出码 0'
          : test.exit == null
            ? '未完成'
            : test.empty || test.invalid
              ? '未通过核验'
              : `退出码 ${test.exit}`
        return `<div class="git-check">${tag(ok ? (auxiliary ? 'pending' : 'agree') : 'change', state)}<code>${esc(test.repo)}${test.path && test.path !== '.' ? `/${esc(test.path)}` : ''} ${esc(test.argv?.join(' '))}</code></div>
       ${
         test.withRepos
           ? `<small>${auxiliary ? '跨仓检查' : '联合复测'} · ${Object.entries(test.withRepos)
               .map(([repo, commit]) => `${esc(repo)} ${short(commit)}`)
               .join('　')}</small>`
           : ''
       }
       <small>${short(test.commit)}${test.seconds != null ? ` · ${esc(test.seconds)} 秒` : ''}${test.note ? ` · ${esc(test.note)}` : ''}</small>`
      })
      .join('')
    return (
      stage +
      git.commits.map((row) => commit(row, a)).join('') +
      (git.parents.length
        ? `<small>已载入 ${git.parents.map((r) => `${esc(r.repository)} · ${short(r.commit)}`).join('，')}</small>`
        : '') +
      tests
    )
  }

  const patch = (text) =>
    text
      .split('\n')
      .map((line) => {
        if (line.startsWith('diff --git ')) {
          return `<b>${esc(line)}</b>`
        }
        const type = line.startsWith('+')
          ? 'insert'
          : line.startsWith('-')
            ? 'delete'
            : line.startsWith('@@')
              ? 'hunk'
              : ''
        return type ? `<span class="${type}">${esc(line)}</span>` : esc(line)
      })
      .join('\n')

  async function hub() {
    const pid = projectId
    const p = db.project
    const rows = history()
    const active = enabled()
    const title = active ? '团队本地分支' : 'Git 分支开发'
    const summary = `<p>${notice}</p><div id="gitSources"><small>正在核对本地提交…</small></div>`
    const changes = rows
      .map(
        ({ t, task, a, row }) =>
          `<div class="git-history"><small>${esc(t.id)} · ${esc(task.id)} · ${esc(a.owner)}　${esc(task.title)}</small>${commit(row, a)}</div>`
      )
      .join('')
    modal(
      title,
      summary +
        (active
          ? '<small>已开启。可在「模型与权限」中关闭。授权变更会停止正在进行的分支工作。</small>'
          : `<p>本次对本团队的 ${p.repositories.length} 个仓库授权。${p.autonomy.autopilot ? '' : '同时开启 PM 自主推进。'}保存不会启动模型，旧议题可以手动继续。</p>`) +
        (rows.length
          ? `<h3>本地提交 · ${rows.length}</h3>${changes}`
          : active
            ? '<p>有实际改动时，员工的分支和提交会出现在这里。</p>'
            : ''),
      active ? undefined : '开启分支开发',
      async () => {
        await window.OneiroiChoices.save({}, { ...p.autonomy, autopilot: true, branches: true })
        toast('分支开发已开启，选择原议题继续或提个新想法')
      }
    )
    const target = $('#gitSources')
    const submit = $('#confirm')
    if (submit) {
      submit.disabled = true
    }
    try {
      const info = await api({ action: 'git_info', actor: 'human' })
      if (pid !== projectId || !target.isConnected) {
        return
      }
      const same =
        JSON.stringify(info.repositories.map((r) => r.path)) ===
        JSON.stringify(p.repositories.map((r) => r.path))
      if (!same) {
        throw new Error('仓库范围已变化，请关闭后再试。')
      }
      target.innerHTML = `${info.repositories
        .map(
          (
            r
          ) => `<div class="git-source"><div class="spread"><b>${esc(r.repository)}</b>${r.error ? '' : `<code>${esc(r.current)} · ${short(r.base)}${r.sparse ? ' · 稀疏检出' : ''}</code>`}</div>
        <small>${esc(r.path)}</small>${r.error ? `<p>${esc(r.error)}</p>` : ''}</div>`
        )
        .join(
          ''
        )}<small>每轮取本机当前提交，不含未提交改动。远程导入的副本不会自动拉取更新。</small>`
      if (submit) {
        submit.disabled = info.repositories.some((r) => r.error)
      }
    } catch (error) {
      target.textContent = error.message
    }
  }
  async function handle(action, id) {
    if (action === 'git-hub') {
      return hub()
    }
    if (action === 'git-copy') {
      await navigator.clipboard.writeText(id)
      return toast('已复制本地分支名')
    }
    if (action === 'git-diff') {
      const [attempt, repoId] = id.split('/')
      const pid = projectId
      const fromHub = !!$('#dialog[open] #gitSources')
      modal('本地提交改动', '<div id="gitPreview">正在读取提交…</div>')
      const block = $('#gitPreview')
      try {
        const row = await api({ action: 'git_diff', actor: 'human', attempt, repoId })
        if (pid !== projectId || !block.isConnected) {
          return
        }
        block.innerHTML = `<div class="spread"><b>${esc(row.repository)}</b><code>${short(row.start)} → ${short(row.commit)}</code></div>
          <code class="git-ref">${icon('branch')}${esc(row.branch)}</code>
          <div class="tags">${fromHub ? btn('git-hub', '返回分支列表', 'text') : ''}${btn('git-copy', '复制分支名', 'text', row.branch)}</div>
          <pre class="git-patch">${patch(row.text)}</pre>${row.truncated ? '<small>预览前 200 KB。完整内容可在本机用 Git 查看。</small>' : ''}`
      } catch (error) {
        block.textContent = error.message
      }
    }
  }
  return { entry, enabled, handle, proof, notice }
})()
