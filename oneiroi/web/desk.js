'use strict'

window.OneiroiDesk = (() => {
  const drive = () => window.OneiroiDrive
  const last = (x) => x.attempts?.at(-1)
  const dependencies = (t, x) => (x.after || []).map((n) => t.tasks[n - 1]).filter(Boolean)
  const waiting = (t, x) => dependencies(t, x).filter((a) => !a.done)
  const name = (x) => `${x.owner} · ${x.id}`
  const defaultTab = (t) => (t && t.status === 'decided' && t.tasks.length ? 'tasks' : 'chat')
  const memberWait = (tasks) => {
    if (
      !tasks.length ||
      tasks.some((x) => x.topic.status !== 'decided' || !waiting(x.topic, x).length)
    ) {
      return ''
    }
    return `等 ${[...new Set(tasks.flatMap((x) => waiting(x.topic, x).map((a) => a.owner)))].join('、')} 交付`
  }

  function hint(t, x) {
    if (t.status === 'paused') {
      return t.pauseReason
    }
    if (x.done) {
      return ''
    }
    if (t.status !== 'decided') {
      return ''
    }
    const blocked = waiting(t, x)
    if (blocked.length) {
      return `等待 ${blocked.map(name).join('、')} 交付`
    }
    const a = last(x)
    if (['external', 'blocked'].includes(a?.state)) {
      return a.detail || a.file?.verification || ''
    }
    if (a?.state === 'claimed') {
      return drive().startReceipt(t, x)
        ? '已收到开工回执，等待交付证据。无法据此判断进程是否在线。'
        : '已接单，等待执行端报告开工'
    }
    if (a?.state === 'submitted') {
      return '已交回，等待 PM 核验'
    }
    if (a?.state === 'working' && !t.job) {
      return '本轮已中断，可沿用分工继续'
    }
    if (a?.state === 'working') {
      return a.stage || '等待执行回执'
    }
    const previous = t.tasks
      .slice(0, t.tasks.indexOf(x))
      .find((y) => y.owner === x.owner && !y.done && last(y)?.state === 'working')
    return previous && t.job ? `${x.owner} 正在处理 ${previous.id}` : ''
  }

  function task(t, x) {
    const deps = dependencies(t, x)
    const parent = deps
      .map((y) =>
        btn('desk-task', `${esc(name(y))}${y.done ? ' ✓' : ''}`, 'task-jump', `${t.id}/${y.id}`)
      )
      .join('')
    const meta = [x.id, { code: '代码实现', test: '独立复测', report: '说明' }[x.kind]].filter(
      Boolean
    )
    const a = last(x)
    const why = hint(t, x)
    const showHint = why && !['external', 'blocked', 'working'].includes(a?.state)
    const reported = drive().startReceipt(t, x)
    const signal = a?.executed || reported
    const events = [
      a?.claimedAt && `${a.claimedAt.slice(11, 19)} 接单`,
      signal && `${signal.slice(11, 19)} ${reported ? '执行端开工' : '模型开始处理'}`,
      a?.returned && `${a.returned.slice(11, 19)} 返回`,
      a?.operations && `${a.operations} 次命令`,
      a?.edits && `${a.edits} 次文件变更`
    ].filter(Boolean)
    return `<div class="task-refs"><small>${esc(meta.join(' · '))}</small>${parent ? `<span>依赖</span>${parent}` : ''}</div>
      ${showHint ? `<small class="task-hint">${esc(why)}</small>` : ''}
      ${events.length ? `<small class="task-time">${esc(events.join(' · '))}</small>` : ''}`
  }

  function worklist(t) {
    if (t.status !== 'decided' || !t.tasks.length) {
      return ''
    }
    const rows = t.tasks.map((x) => {
      const a = last(x)
      const flag = !x.done && ['blocked', 'external'].includes(a?.state)
      const w = waiting(t, x)
      const sub = hint(t, x)
      const state = w.length
        ? `等 ${[...new Set(w.map((a) => a.owner))].join('、')}`
        : drive().taskState(t, x)
      return `<button type="button" class="work-row ${flag ? 'attention' : ''}" data-a="desk-task" data-id="${esc(t.id)}/${esc(x.id)}">
        <span class="work-who">${esc(x.owner)}</span>
        <span class="work-text"><span>${esc(x.title)}</span>${flag && sub ? `<small>${esc(sub)}</small>` : ''}</span>
        <span class="work-status ${x.done ? 'passed' : ''}">${esc(state)}</span>
      </button>`
    })
    return `<div class="work-rows">${rows.join('')}</div>`
  }

  function evidence(t) {
    const commits = t.tasks.flatMap((x) => x.attempts || []).flatMap((a) => a.git?.commits || [])
    const tests = t.tasks.flatMap((x) => last(x)?.git?.checks || [])
    const ok = tests.filter((q) => q.exit === 0 && !q.empty && !q.invalid).length
    const passed = t.tasks.filter((x) => x.done).length
    const messages = [
      t.tasks.length ? `已交付 ${passed} / ${t.tasks.length}` : '',
      commits.length && `${commits.length} 次提交`,
      tests.length && `最近复测 ${ok} / ${tests.length} 通过`
    ].filter(Boolean)
    const repos =
      t.progress?.repositories?.map(
        (r) =>
          `${r.repository} ${r.start && r.start !== r.base ? '起点' : r.current || ''} ${(r.start || r.base).slice(0, 9)}`
      ) || []
    return `<div class="work-evidence-line"><small>${esc(messages.join(' · '))}</small>
     ${repos.length ? btn('git-hub', esc(repos.join('　')), 'text repo-ref', '', 'branch') : ''}</div>`
  }

  function priority(t) {
    if (!t.job && t.progress?.question && t.status !== 'paused') {
      return 0
    }
    if (t.job) {
      return t.job.queued ? 3 : 1
    }
    if (
      t.error ||
      t.status === 'paused' ||
      t.tasks.some((x) => !x.done && ['external', 'blocked'].includes(last(x)?.state))
    ) {
      return 2
    }
    if (t.status !== 'decided' || t.tasks.some((x) => !x.done)) {
      return 4
    }
    return 5
  }

  function focusRow(t) {
    const run = t.job && !t.job.queued
    const driveJob = run && t.job.kind === 'drive'
    const tasks = t.status === 'decided'
    const votes = Object.keys(t.reviews || {})
    const pending = t.reviewers.filter((id) => !votes.includes(id))
    const meta = driveJob
      ? `本轮 ${drive().duration(t.job.started)} · ${t.progress.used} / ${t.progress.limit} 次调用`
      : ''
    const review =
      t.reviewers.length && t.status === 'review'
        ? `已评审 ${votes.length}/${t.reviewers.length}${pending.length ? ` · 等 ${pending.join('、')}` : ''}`
        : ''
    const issue = !t.job && (t.error || t.progress?.question || t.status === 'paused')
    const detail = drive().explanation(t)
    const covered =
      tasks &&
      (t.tasks.every((x) => x.done) || t.tasks.some((x) => !x.done && last(x)?.state === 'blocked'))
    const body =
      issue || (run ? !driveJob || !Object.keys(t.progress.active || {}).length : !covered)
        ? detail
        : ''
    return `<article class="work-focus">
      <div class="spread work-head"><div class="tags">${drive().badge(t)}<strong>${esc(t.title)}</strong></div>
      <div class="drive-actions">${window.OneiroiTalk.iterationButton(t)}${drive().action(t)}${btn('topic', '查看进展', 'outline', t.id)}</div></div>
      ${body ? `<p class="work-next">${esc(body)}</p>` : ''}
      ${meta || review ? `<small>${meta}${meta && review ? ' · ' : ''}${esc(review)}</small>` : ''}
      ${drive().waitDetails(t)}${worklist(t)}
      ${tasks ? evidence(t) : drive().latest(t)}
      ${drive().retrospective(t)}
    </article>`
  }

  function overview() {
    const items = [...db.topics].sort(
      (a, b) => priority(a) - priority(b) || b.updated.localeCompare(a.updated)
    )
    const pending = items.filter((t) => priority(t) < 5)
    const activeCount = items.filter((t) => t.job && !t.job.queued).length
    const waiting = db.schedule.waiting.length
    const rows = (pending.length ? pending : items).slice(
      0,
      pending.length ? Math.max(3, activeCount + 1) : 1
    )
    const talk = db.project.autonomy.talk && db.modes.codex
    const caption = activeCount
      ? `正在推进　${activeCount} / ${db.schedule.limit}`
      : pending.length
        ? '待跟进'
        : rows.length
          ? '最近交付'
          : '开始工作'
    const name = window.OneiroiChoices.label(db.project.profiles.pm)
    return `<section class="drive-state overview-drive work-desk">
     <div data-drive-service hidden></div>
     <div class="spread desk-toolbar"><b>${caption}</b>${waiting ? `<small>排队 ${waiting} 项 · 空位自动接续</small>` : ''}
     ${talk ? btn('desk-chat', `问 PM <small>${name}</small>`, 'desk-talk', 'pm', 'pm') : ''}</div>
     ${rows.map(focusRow).join('') || '<p class="intro">直接问 PM，或把一个想法交给团队执行。</p>'}
     ${pending.length > rows.length ? btn('view', `查看其余 ${pending.length - rows.length} 项`, 'text', 'pm') : ''}</section>`
  }

  function intakeMode(d) {
    if (!d.autonomy.autopilot) {
      return ''
    }
    return `<div class="intake-mode">
    ${drive().toggle('workBranches', '允许员工在独立分支上开发', d.autonomy.branches)}
    <small>${d.autonomy.branches ? '读取已提交的代码，可本地提交和复测，不推送。' : '关闭时仅交付材料，无法修改代码。'}</small></div>`
  }

  document.addEventListener('change', (e) => {
    if (e.target.id === 'workBranches') {
      draft.autonomy.branches = e.target.checked
      renderIntake()
      $('#workBranches')?.focus({ preventScroll: true })
    }
  })

  function complete(t, id) {
    const project = projectId
    const task = t.tasks.find((x) => x.id === id)
    const a = last(task)
    const commits = a?.git?.commits || []
    const supplement = a?.state === 'external' && commits.length
    const spec = {
      actor: 'human',
      id: t.id,
      task: id,
      version: t.version,
      attempt: a?.id,
      teamVersion: db.project.teamVersion
    }
    const unblocks = t.tasks.filter(
      (x) => !x.done && x.id !== id && waiting(t, x).some((y) => y.id === id)
    )
    const canResume =
      drive().auto() &&
      t.tasks.some(
        (x) =>
          !x.done &&
          x.id !== id &&
          last(x)?.state !== 'claimed' &&
          waiting(t, x).every((y) => y.id === id)
      )
    const next = unblocks.map((x) => x.owner).filter((x, i, all) => all.indexOf(x) === i)
    let report
    modal(
      supplement ? '补充外部核验' : '登记交付',
      `<small>${esc(t.id)} · ${esc(id)} · ${role(task.owner)}</small><p>${esc(task.title)}</p>
       ${
         supplement
           ? `<div class="receipt-bases">${commits.map((r) => `<code>${esc(r.repository)} · ${esc(r.commit.slice(0, 12))}</code>`).join('')}</div>
         <p>${esc(a.detail || a.file?.verification)}</p>
         <label for="importReport">导入复测回执 · 可选</label>
         <input type="file" accept=".json,application/json" id="importReport">
         <small id="receiptStatus" role="status">只核对任务和提交信息，不运行文件中的命令。请确认结果来源可信。</small>`
           : ''
       }
       ${field('evidence', '结果与验证证据', '', 4, '提交编号、验证命令、测试结果或文档路径…')}
       ${next.length ? `<small>依赖本任务的成员 · ${esc(next.join('、'))}</small>` : ''}
       ${
         canResume
           ? `<div class="continue-work">${drive().toggle('resumeDelivery', '登记后让 PM 继续剩余分工', false)}
         <small>会启动新一轮协作，最多 24 次模型调用。${window.OneiroiGit.enabled() ? '按当前授权在本地分支上工作。' : ''}</small></div>`
           : ''
       }`,
      '确认已交付',
      async ({ evidence }) => {
        if (project !== projectId) {
          throw new Error('项目已切换，请重新核对')
        }
        const resume = !!$('#resumeDelivery')?.checked
        await api({ action: 'complete', ...spec, report, evidence, resume })
        if (resume) {
          active = t.id
          view = 'room'
          tab = 'tasks'
          window.scrollTo(0, 0)
        }
        toast(resume ? '证据已保存，可查看后续分工' : '已登记交付证据')
      }
    )
    const input = $('#importReport')
    if (!input) {
      return
    }
    let serial = 0,
      generated = ''
    input.onchange = async () => {
      const file = input.files[0],
        seq = ++serial
      const evidence = $('#f-evidence')
      const button = $('#confirm')
      const status = $('#receiptStatus')
      if (generated && evidence.value === generated) {
        evidence.value = ''
      }
      report = undefined
      if (!file) {
        button.disabled = false
        status.textContent = '可直接填写并确认交付证据。'
        return
      }
      button.disabled = true
      status.textContent = '正在核对项目、版本和提交…'
      try {
        if (file.size > 32768) {
          throw new Error('请选择不超过 32 KB 的 JSON 回执')
        }
        const data = JSON.parse(await file.text())
        if (!input.isConnected || seq !== serial || project !== projectId) {
          return
        }
        const proof = await api({ action: 'verification_preview', ...spec, report: data })
        if (!input.isConnected || seq !== serial) {
          return
        }
        report = data
        generated = `${proof.summary}\n${proof.command}\n提交 · ${proof.commits.join('、')}\n退出码 0`
        evidence.value = evidence.value.trim() ? `${evidence.value}\n${generated}` : generated
        status.textContent = '已匹配当前执行编号及全部提交。请核对下方证据后确认。'
      } catch (error) {
        if (seq !== serial) {
          return
        }
        input.value = ''
        status.textContent =
          error instanceof SyntaxError ? '文件不是有效的 JSON 回执。' : error.message
      } finally {
        if (seq === serial) {
          button.disabled = false
        }
      }
    }
  }

  function handle(action, id) {
    if (action === 'desk-chat') {
      return window.OneiroiTalk.open(id)
    }
    if (action === 'desk-task') {
      const [tid, taskId] = id.split('/')
      if (!db.topics.find((t) => t.id === tid)?.tasks.some((x) => x.id === taskId)) {
        return
      }
      if ($('#dialog').open) {
        $('#dialog').close()
      }
      window.OneiroiStaff.leaveIntake()
      active = tid
      view = 'room'
      tab = 'tasks'
      render()
      const row = document.getElementById(`task-${tid}-${taskId}`)
      if (row) {
        row.tabIndex = -1
        row.focus({ preventScroll: true })
        row.scrollIntoView({ block: 'center' })
      }
    }
  }
  return { handle, complete, overview, defaultTab, task, memberWait, intakeMode, hint }
})()
