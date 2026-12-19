'use strict'
const $ = (s) => document.querySelector(s)
const esc = (s) =>
  String(s ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]
  )
const paths = {
  room: 'M5 4h14a2 2 0 012 2v10a2 2 0 01-2 2H9l-5 3v-3a2 2 0 01-1-2V6a2 2 0 012-2M7 9h10m-10 4h6',
  team: 'M15 21v-2a5 5 0 00-5-5H7a5 5 0 00-5 5v2M12 7a4 4 0 11-8 0 4 4 0 018 0m4-4a4 4 0 010 8m2 3a5 5 0 014 5v2',
  book: 'M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14',
  tasks: 'M20 12v7a2 2 0 01-2 2H5a2 2 0 01-2-2V6a2 2 0 012-2h10M8 11l4 4 10-12',
  done: 'M21 11a9 9 0 11-8-8M8 11l4 4 10-12',
  todo: 'M21 12a9 9 0 11-18 0 9 9 0 0118 0',
  plus: 'M12 5v14M5 12h14',
  menu: 'M3 5h18M3 12h18M3 19h18',
  close: 'M6 6l12 12M18 6L6 18',
  plug: 'M8 3v6M16 3v6M4 9h16M6 9v4a6 6 0 0012 0V9m-6 10v3',
  send: 'M3 11L21 3l-7 18-3-7-8-3zm8 3L21 3',
  play: 'M7 4l13 8-13 8Z',
  pm: 'M12 3v5M4 20V8h16v12H4zm5-7v2m6-2v2M2 12v4m20-4v4',
  arch: 'M12 3L2 8l10 5 10-5-10-5zm-10 9 10 5 10-5M2 16l10 5 10-5',
  dev: 'M7 7l-5 5 5 5m10-10 5 5-5 5M14 4l-4 16',
  qa: 'M12 3L4 6v5q0 7 8 10 8-3 8-10V6l-8-3Zm-4 9 3 3 5-6',
  pause: 'M8 5v14M16 5v14',
  edit: 'M16 4l4 4M3 21l5-1L21 7l-4-4L4 16l-1 5Z',
  paper: 'M5 3h10l4 4v14H5V3m9 0v5h5M9 12h6m-6 4h4'
}
const icon = (k) => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[k]}"/></svg>`
const btn = (a, text, cls = '', id = '', ico = '', disabled = false) =>
  `<button type="button" data-a="${a}" data-id="${esc(id)}" class="${cls}" ${disabled ? 'disabled' : ''}>${ico ? icon(ico) : ''}${text}</button>`
const token = $('meta[name=local-access]').content
let projectId = localStorage.getItem('oneiroi.project') || 'demo'
let db,
  active,
  view = localStorage.getItem('oneiroi.chat') === projectId ? 'talk' : 'org',
  tab = 'chat',
  notify,
  snapshot,
  requestSerial = 0
paths.org = 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z'
paths.guide = paths.paper
const pages = {
  org: '团队总览',
  room: '议题与会议',
  pm: 'PM 跟进',
  tasks: '任务看板',
  book: '知识库',
  team: '成员与身份',
  guide: '协作指南'
}
const labels = {
  allocation: 'PM 调配',
  review: '待评审',
  decided: '已生效',
  paused: '待复核',
  agree: '同意',
  change: '需修改',
  unaffected: '无影响',
  minutes: '会议纪要',
  plan: '方案提议',
  publish: '已发布',
  pause: '复核请求',
  complete: '已交付'
}
const current = () => db.topics.find((t) => t.id === active)
const role = (r) => (r === 'human' ? '我' : r === 'pm' ? 'PM' : esc(r))
function initials(id) {
  const parts = id.split(/[-_]/).filter(Boolean)
  return (parts.length > 1 ? parts[0][0] + parts.at(-1)[0] : id.slice(0, 2)).toUpperCase()
}
const avatar = (r) =>
  `<span class="avatar ${esc(r)}">${['pm', 'arch', 'dev', 'qa'].includes(r) ? icon(r) : esc(r === 'human' ? '我' : initials(r))}</span>`
const tag = (s, name) => `<span class="pill ${esc(s)}">${esc(name || labels[s])}</span>`
const stamp = (m) => esc(m.at?.slice(11, 16))
const itemTitle = (t) =>
  `<span class="ref">${esc(t.id)} · v${t.version}</span> ${window.OneiroiDrive.badge(t)} ${t.sample ? tag('sample', '演示') : ''}`
const reviewers = (t) => Object.values(t.reviews)
let firstVisit = true
async function api(payload, signal) {
  const res = await fetch(payload ? '/api/action' : '/api/state', {
    signal,
    headers: {
      'X-Oneiroi-Project': projectId,
      ...(!payload && view === 'talk' ? { 'X-Oneiroi-Peer': window.OneiroiTalk.peer() } : {}),
      Authorization: `Bearer ${token}`,
      'Content-Type': 'application/json'
    },
    method: payload ? 'POST' : 'GET',
    body: payload ? JSON.stringify(payload) : undefined
  })
  const data = await res.json()
  if (!res.ok) {
    if (!payload && data.error === '项目尚未创建' && projectId !== 'demo') {
      projectId = 'demo'
      localStorage.removeItem('oneiroi.project')
      return api()
    }
    throw new Error(data.error || '请检查服务状态')
  }
  return data
}
function toast(s) {
  clearTimeout(notify)
  $('#toast').textContent = s
  $('#toast').hidden = false
  notify = setTimeout(() => ($('#toast').hidden = true), 3800)
}
async function refresh(force = false) {
  const serial = ++requestSerial
  try {
    const next = await api()
    if (serial !== requestSerial) {
      return
    }
    window.OneiroiDrive.connected()
    const raw = JSON.stringify(next)
    if (!force && (raw === snapshot || $('#dialog').open || window.OneiroiTalk.editing())) {
      return
    }
    const previous = currentVersion()
    const body = $('#body')?.value,
      target = $('#target')?.value,
      focus = document.activeElement?.id
    const memberFilter = $('#memberSearch')?.value
    const mailFilter = $('#mailFilter')?.value
    const query = $('#query')?.value
    const updated = next.intakes.find(
      (j) =>
        ['ready', 'question', 'failed'].includes(j.state) &&
        db?.intakes?.some((old) => old.id === j.id && old.state === 'running')
    )
    if (view !== 'staff' && updated) {
      const label =
        updated.state === 'question'
          ? 'PM 有问题等你确认'
          : updated.state === 'ready'
            ? '已收到组队建议'
            : '组队遇到问题，需求已保存'
      toast(`${updated.title} · ${label}`)
    }
    db = next
    snapshot = raw
    if (!current()) {
      active = db.topics[0]?.id
    }
    if (firstVisit) {
      firstVisit = false
      await window.OneiroiStaff.intakeLanding()
    }
    if (view === 'staff' && !force && $('#page .intake')) {
      window.OneiroiStaff.renderSidebar()
      return
    }
    render()
    if (body && $('#body')) {
      $('#body').value = body
      $('#target').value = target
      if (previous !== currentVersion()) {
        toast('提案版本已变化，请核对后再发送')
      }
      if (focus === 'body') {
        $('#body').focus({ preventScroll: true })
      }
    }
    if (mailFilter && $('#mailFilter')) {
      $('#mailFilter').value = mailFilter
      window.OneiroiDrive.filterMail()
    }
    if (memberFilter && $('#memberSearch')) {
      $('#memberSearch').value = memberFilter
      $('#memberSearch').dispatchEvent(new Event('input', { bubbles: true }))
      if (focus === 'memberSearch') {
        $('#memberSearch').focus({ preventScroll: true })
      }
    }
    if (query && $('#query')) {
      $('#query').value = query
      filterBook()
      if (focus === 'query') {
        $('#query').focus()
      }
    }
  } catch (err) {
    toast(err.message === 'Failed to fetch' ? '连接中断，请重新启动本地工作台' : err.message)
  }
}
function currentVersion() {
  return db && current()?.version
}
function render() {
  const selection = window.OneiroiTalk.position()
  if (view === 'talk') {
    localStorage.setItem('oneiroi.chat', projectId)
  } else if (localStorage.getItem('oneiroi.chat') === projectId) {
    localStorage.removeItem('oneiroi.chat')
  }
  if (view !== 'talk') {
    window.OneiroiTalk.unsubscribe()
  }
  const t = current(),
    room = view === 'room' && t
  window.OneiroiStaff.renderSidebar()
  document.body.classList.toggle('staff', view === 'staff')
  if (view === 'staff') {
    return window.OneiroiStaff.renderIntake()
  }
  const actions =
    view === 'talk'
      ? btn('choices-admin', '模型与权限', 'quiet', '', 'tuning')
      : view === 'org'
        ? window.OneiroiDrive.topAction()
        : room
          ? t.status === 'review'
            ? btn('revise', '修订提案', 'outline', '', 'edit', !!t.job) +
              (t.canPublish
                ? btn('publish', '发布决策', 'primary', '', 'done')
                : btn(
                    'meeting',
                    t.job?.queued ? '排队中' : t.job ? '进行中' : '单次会议',
                    'outline',
                    '',
                    'play',
                    !!t.job || !!t.progress?.question
                  ))
            : btn('revise', '发起复核', 'outline', '', 'edit', !!t.job)
          : window.OneiroiDrive.topAction()
  $('#bar').innerHTML =
    `<div class="row">${btn('menu', '<span aria-label="菜单"></span>', 'mobile', '', 'menu')}${btn('staff-pane', '<span class="sr">展开侧栏</span>', 'unfold', '', 'pane')}<span class="muted desktop">${esc(db.project.title.slice(0, 24))} <span class="slash">/</span></span><strong>${pages[view]}</strong></div><div class="row">${actions}</div>`
  $('#page').innerHTML = room ? meeting(t) : directory()
  if (view === 'org' || view === 'team') {
    window.OneiroiRepos.showSources()
  }
  if (view === 'talk') {
    window.OneiroiTalk.restore(selection)
  }
}
function meeting(t) {
  const v = t.version,
    votes = reviewers(t),
    blocked = votes.filter((r) => r.verdict === 'change').length
  const d = t.status === 'decided' ? t.decisions.at(-1) : null
  const unassigned = !t.reviewers.length
  const history = t.messages.filter(
    (m) => m.version === v && m.kind !== 'event' && m.kind !== 'plan'
  )
  return `<div class="meeting"><div class="main">
    <div class="tags eyebrow">${itemTitle(t)}</div>
    <h1>${esc(t.title)}</h1>${t.title === t.goal ? '' : window.OneiroiDrive.intro(t.goal)}
    ${t.status === 'paused' ? '' : window.OneiroiDrive.briefing(t)}
    ${t.status === 'paused' ? `<div class="notice">已暂停执行 · ${esc(t.pauseReason)}</div>` : ''}
    <div class="tabs">${[
      ['chat', '讨论记录'],
      ['tasks', '任务分工'],
      ['history', '决策与版本']
    ]
      .map(([k, n]) => btn('tab', n, k === tab ? 'chosen' : '', k))
      .join('')}</div>
    ${
      tab === 'chat'
        ? `<div class="callout ${d ? 'green' : ''}"><h3>${icon(d ? 'done' : 'pm')}${d ? '当前决策' : unassigned ? '项目目标' : 'PM 提案'}</h3><p>${esc(d?.conclusion || t.summary)}</p></div>
    <div class="stream">${history.map(entry).join('') || '<p class="intro">暂无回复。成员的评审、分歧和交付记录会出现在这里。</p>'}</div>
    <form class="composer" id="compose"><textarea id="body" maxlength="6000" required placeholder="补充背景、报告影响，或向成员提问…" aria-label="讨论内容"></textarea>
    <div class="spread"><div class="row"><select id="target" aria-label="收件人"><option value="all">@ 全体成员</option>${roleOptions('')}</select><small>仅在议题中留言</small></div><div class="row">${db.project.autonomy.talk && db.modes.codex ? btn('talk-room', '转到对话提问', 'outline') : ''}<button class="primary">${icon('send')}留言</button></div></div></form>`
        : tab === 'tasks'
          ? taskCards(t)
          : versions(t)
    }
    </div>
    <aside class="rail"><section><div class="spread"><h3>领域评审</h3><small>${unassigned ? '尚未邀请' : `${votes.length} / ${t.reviewers.length} 已回复`}</small></div>
    ${t.reviewers.map((r) => `<div class="person">${avatar(r)}${role(r)}${t.reviews[r] ? tag(t.reviews[r].verdict, t.reviews[r].recordedBy === 'human' ? `代录 · ${labels[t.reviews[r].verdict]}` : '') : tag('', '待回应')}</div>`).join('')}
    ${t.status === 'review' && !unassigned ? `<div class="spread"><small>${blocked ? `${blocked} 项修改意见` : t.canPublish ? '满足发布条件' : '等待领域确认'}</small>${t.routing ? '' : btn('review', '代录意见', 'text', '', '', !!t.job)}</div>` : ''}
    </section>
    ${t.walkthrough && v === 1 && t.status === 'review' ? `<section><h3>试一试</h3><div><p class="muted">让 PM 采纳异议，调整方案后再请三位成员复核。</p></div>${btn('walkthrough', '体验第二轮评审 →', 'wide outline', '', '', !!t.job)}<small>使用预置示例，不消耗模型额度</small></section>` : ''}
    <section><div class="spread"><h3>任务分工</h3>${btn('tab', '查看全部', 'text', 'tasks')}</div>
    ${unassigned ? '<small>等待 PM 确认任务和负责人。</small>' : ''}
    ${t.tasks.map((x) => `<div class="task ${x.done ? 'done' : ''}">${icon(x.done ? 'done' : 'todo')}<p>${esc(x.title)}</p><small>${role(x.owner)}</small></div>`).join('')}
    </section>
    ${t.depends.length ? `<section><h3>依赖决策</h3>${t.depends.map((id) => btn('topic', esc(db.topics.find((x) => x.id === id)?.title), 'text', id, 'book')).join('')}</section>` : ''}
    <section>${btn('draft', '记录知识草稿', 'wide outline', '', 'paper')}
    ${t.status === 'review' && t.canPublish ? btn('meeting', '整理会议纪要', 'wide outline', '', 'pm') : ''}
    ${t.status !== 'paused' ? btn('pause', '暂停并提出复核', 'wide danger', '', 'pause') : ''}</section></aside></div>`
}
function entry(m) {
  return `<div class="entry">${avatar(m.author)}<div class="grow"><div class="tags"><b>${role(m.author)}</b>${m.to !== 'all' ? `<small>→ ${role(m.to)}</small>` : ''}${labels[m.kind] ? tag(m.kind) : ''}${m.profile ? `<small class="agent-setting">${esc(m.profile)}</small>` : ''}<time>${stamp(m)}</time></div><p>${esc(m.body)}</p></div></div>`
}
function taskCards(t, global = false) {
  if (!global && !t.tasks.length) {
    return '<p class="intro">PM 尚未分工，确定任务后会显示在这里。</p>'
  }
  return t.tasks
    .map(
      (x) => `<div class="card task-receipt" id="task-${esc(t.id)}-${esc(x.id)}">
    <div class="spread"><div class="row">${avatar(x.owner)}<b>${role(x.owner)}</b>${tag(t.status === 'decided' && x.done ? 'agree' : '', window.OneiroiDrive.taskState(t, x))}</div>
    ${!t.job && !x.done && t.status === 'decided' && (x.after || []).every((n) => t.tasks[n - 1].done) ? btn('complete', '登记交付', 'outline', `${t.id}/${x.id}`) : ''}</div>
    <p>${esc(x.title)}</p>${x.requirements ? `<p class="muted">${esc(x.requirements)}</p>` : ''}${window.OneiroiDesk.task(t, x)}${window.OneiroiDrive.results(t, x)}${x.evidence && !x.attempts?.at(-1)?.git ? `<small>交付证据 · ${esc(x.evidence)}</small>` : ''}
    ${x.evidence && x.attempts?.at(-1)?.git && x.deliveredBy === 'human' ? `<p class="manual-proof">负责人登记 · ${esc(x.evidence)}</p>` : ''}
    ${global ? btn('topic', `${esc(t.title)} ↗`, 'text', t.id) : ''}</div>`
    )
    .join('')
}
function decision(d) {
  return `<p>${esc(d.conclusion)}</p><p><b>影响范围</b>　${esc(d.impact)}</p><p><b>复核条件</b>　${esc(d.revisit)}</p>`
}
function versions(t) {
  return `<div class="card"><div class="tags">${itemTitle(t)}</div>
    ${t.status === 'decided' ? decision(t.decisions.at(-1)) : t.minutes ? `<h3>纪要草稿</h3>${decision(t.minutes)}` : `<p>${esc(t.summary)}</p>`}
    ${t.drafts
      .filter((d) => d.version === t.version)
      .map(
        (d) => `<details><summary>草稿 · ${esc(d.source)}</summary><p>${esc(d.body)}</p></details>`
      )
      .join('')}</div>
    ${t.archive
      .map((_, i) => t.archive[t.archive.length - 1 - i])
      .map(
        (
          a
        ) => `<details class="card"><summary>v${a.version} · 历史记录 · ${esc(a.summary)}</summary>
    ${t.decisions
      .filter((d) => d.version === a.version)
      .map(decision)
      .join('')}
    ${t.messages
      .filter((m) => m.version === a.version)
      .map(entry)
      .join('')}
    ${a.tasks.map((x) => `<p>${role(x.owner)} · ${esc(x.title)}<small>${esc(x.evidence)}</small></p>${window.OneiroiDrive.results(t, x)}`).join('')}</details>`
      )
      .join('')}`
}
function followup() {
  /** @type {Record<string, string[]>} */
  const groups = {
    需要你判断: [],
    暂停与异常: [],
    正在进行: [],
    排队中: [],
    尚有分歧: [],
    等待评审: [],
    可以发布: [],
    跟进交付: []
  }
  for (const t of db.topics) {
    const missing = t.reviewers.filter((k) => !t.reviews[k])
    const objections = t.reviewers.filter((k) => t.reviews[k]?.verdict === 'change')
    const pending = t.tasks.filter((task) => !task.done)
    let group = '暂停与异常',
      reason = ''
    if (t.status === 'paused') {
      reason = esc(t.pauseReason)
    } else if (t.job) {
      group = t.job.queued ? '排队中' : '正在进行'
      reason = esc(window.OneiroiDrive.explanation(t))
    } else if (t.progress?.question) {
      group = '需要你判断'
      reason = esc(t.progress.question)
    } else if (t.error) {
      reason = esc(window.OneiroiDrive.explanation(t))
    } else if (t.status === 'decided') {
      if (!pending.length) {
        continue
      }
      group = '跟进交付'
      reason = pending
        .map((x) => `${role(x.owner)} · ${window.OneiroiDrive.taskState(t, x)} · ${esc(x.title)}`)
        .join('\n')
    } else if (!t.reviewers.length) {
      group = '等待评审'
      reason = '等待 PM 确认分工和评审人'
    } else if (objections.length) {
      group = '尚有分歧'
      reason = objections.map((k) => `${role(k)} · ${esc(t.reviews[k].reason)}`).join('\n')
    } else if (missing.length) {
      group = '等待评审'
      reason = `${missing.map(role).join('、')} 尚未回应`
    } else if (t.canPublish) {
      group = '可以发布'
      reason = esc(t.minutes?.conclusion || t.summary)
    } else {
      group = '尚有分歧'
      reason = '所有评审均认为不涉及本领域。请重新确认评审人。'
    }
    groups[group].push(
      `<button class="card" data-a="topic" data-id="${t.id}"><div class="tags">${itemTitle(t)}</div><h3>${esc(t.title)}</h3><p>${reason}</p></button>`
    )
  }
  return (
    Object.entries(groups)
      .filter(([, items]) => items.length)
      .map(
        ([title, items]) => `<h2 class="sidehead">${title} · ${items.length}</h2>${items.join('')}`
      )
      .join('') || '<div class="empty">暂无需要跟进的事项。</div>'
  )
}
function directory() {
  if (view === 'book') {
    return window.OneiroiLibrary.page()
  }
  if (view === 'talk') {
    return window.OneiroiTalk.page()
  }
  if (view === 'inbox') {
    return window.OneiroiDrive.messages()
  }
  if (view === 'guide') {
    return '<iframe title="组织协作图解" class="guide" src="/guide"></iframe>'
  }
  if (view === 'org' || view === 'team') {
    return organization(view === 'org')
  }
  const contents = {
    room: () => '<div class="empty">创建第一个议题，邀请受影响的成员参与决策。</div>',
    pm: () => followup(),
    tasks: () => db.topics.map((t) => taskCards(t, true)).join('')
  }
  const intro = {
    pm: '优先查看需要你判断的事项。PM 的问题、运行进度和待验证的交付都会出现在这里。',
    tasks: '决策生效后可登记交付证据。暂停时，相关任务会同步冻结。',
    room: '从目标开始，把相关成员拉到同一个讨论里。'
  }
  return `<div class="listpage"><h1>${pages[view]}</h1><p class="intro">${intro[view]}</p>${contents[view]()}</div>`
}
function filterBook() {
  window.OneiroiLibrary.filter($('#query').value)
}
function roleOptions(id, roles = Object.keys(db.roles)) {
  return roles
    .map((k) => `<option value="${esc(k)}" ${k === id ? 'selected' : ''}>${role(k)}</option>`)
    .join('')
}

function field(key, label, value = '', rows = 3, hint = '') {
  return `<label for="f-${key}">${label}</label>${rows ? `<textarea id="f-${key}" name="${key}" rows="${rows}" placeholder="${esc(hint)}" required maxlength="6000">${esc(value)}</textarea>` : `<input id="f-${key}" name="${key}" placeholder="${esc(hint)}" value="${esc(value)}" required maxlength="${key === 'title' ? 120 : 512}">`}`
}
const taskRow = (task = {}) =>
  `<div class="taskrow"><div class="row"><select name="owner" aria-label="负责人">${roleOptions(task.owner || 'dev')}</select><input maxlength="256" name="task" required placeholder="交付物与验收条件" value="${esc(task.title)}">${btn('removeTask', '<span aria-label="移除任务"></span>', '', '', 'close')}</div><textarea name="requirements" maxlength="4000" aria-label="验收条件" ${task.requirements ? '' : 'hidden'}>${esc(task.requirements)}</textarea></div>`
function proposalForm(t) {
  return `<label>受影响的评审成员</label>${Object.keys(db.roles)
    .filter((r) => r !== 'pm')
    .map(
      (r) =>
        `<label class="option"><input type="checkbox" name="reviewers" value="${esc(r)}" ${
          (t?.reviewers?.length
            ? t.reviewers
            : Object.keys(db.roles)
                .filter((key) => key !== 'pm')
                .slice(-2)
          ).includes(r)
            ? 'checked'
            : ''
        }>${role(r)}</label>`
    )
    .join('')}
    <label>任务与负责人</label><div id="taskrows">${(t?.tasks?.length ? t.tasks : [{}]).map(taskRow).join('')}</div>${btn('addTask', '添加任务', 'text', '', 'plus')}`
}
function modes() {
  return `<option value="manual">仅本地协作，不调用模型</option>${Object.entries(db.modes)
    .map(
      ([k, ok]) =>
        `<option value="${k}" ${ok ? '' : 'disabled'}>${k === 'codex' ? 'Codex' : 'Claude Code'} · ${ok ? '使用本机 CLI' : '未检测到'}</option>`
    )
    .join('')}`
}
const warning =
  '<p>选择模型会把本议题内容、相关讨论和已引用决策发给对应服务，使用本机登录额度。每位评审最多两轮，PM 负责拆解或整理。若组队时选择了代码摘录，参会成员也会收到。不会修改项目代码。</p>'
function modal(title, content, submit, handler) {
  const d = $('#dialog')
  d.innerHTML = `<form id="modalform"><div class="spread"><h2>${title}</h2>${btn('close', '<span aria-label="关闭"></span>', '', '', 'close')}</div>
    ${content}<div class="notice" id="err" hidden></div>
    <div class="row footer">${btn('close', submit ? '取消' : '关闭')}${submit ? `<button class="primary" id="confirm">${submit}</button>` : ''}</div></form>`
  $('#modalform').onsubmit = async (e) => {
    e.preventDefault()
    if (!submit || $('#confirm').disabled) {
      return
    }
    const f = new FormData(e.target)
    $('#confirm').disabled = true
    try {
      const done = await handler(Object.fromEntries(f), f)
      if (done === false) {
        return
      }
      d.close()
      await refresh(true)
    } catch (err) {
      $('#err').hidden = false
      $('#err').textContent = err.message
      $('#confirm').disabled = false
      $('#err').scrollIntoView({ block: 'nearest' })
    }
  }
  d.showModal()
}
function extractPlan(f) {
  const reviewers = f.getAll('reviewers'),
    titles = f.getAll('task'),
    details = f.getAll('requirements')
  if (!reviewers.length || !titles.length) {
    throw new Error('至少邀请一名评审并指定一项任务')
  }
  return {
    reviewers,
    tasks: f.getAll('owner').map((owner, i) => ({
      owner,
      title: titles[i],
      ...(details[i]?.trim() ? { requirements: details[i].trim() } : {})
    }))
  }
}
function syncMode() {
  const manual = $('#engine').value === 'manual'
  $('#manual').hidden = !manual
  $('#manual').disabled = !manual
  $('#confirm').textContent = manual ? '创建议题' : '交给 PM 开会'
}
function mcpConfig(r) {
  const command = db.python,
    args = [db.adapter, '--project', projectId, '--role', r]
  const env = { ONEIROI_URL: location.origin, ONEIROI_HOME: db.home }
  const server = `oneiroi-${projectId}-${r}`
  const q = JSON.stringify
  const client = $('#connectClient').value
  const profile = db.project.profiles[r]
  const preset =
    client === 'standalone'
      ? `${profile.model ? `model = ${q(profile.model)}\n` : ''}model_reasoning_effort = ${q(profile.effort)}\n\n`
      : ''
  $('#config').textContent =
    client !== 'json'
      ? `${preset}[mcp_servers.${server}]
command = ${q(command)}
args = ${q(args)}

[mcp_servers.${server}.env]
ONEIROI_URL = ${q(env.ONEIROI_URL)}
ONEIROI_HOME = ${q(env.ONEIROI_HOME)}`
      : q({ mcpServers: { [server]: { command, args, env } } }, null, 2)
  $('#connectScope').textContent = `${db.project.title}  /  ${projectId}  /  ${r}`
  $('#profileInfo').textContent =
    client === 'standalone'
      ? '包含当前型号和强度，仅用于该员工独立的空白 config.toml。调配后请重新导出。'
      : client === 'codex'
        ? '此项仅连接 MCP，不修改外部 Codex 的推理设置。'
        : ''
}
async function handle(a, id, el) {
  const t = current()
  const act = (op, extra = {}, x = t) =>
    api({ action: op, id: x?.id, version: x?.version, actor: 'human', ...extra })
  if (
    [
      'createProject',
      'editTeam',
      'person',
      'addMember',
      'removeMember',
      'computeTeam',
      'acceptTeam'
    ].includes(a)
  ) {
    return projectAction(a, id, el)
  }
  if (a.startsWith('library-')) {
    return window.OneiroiLibrary.handle(a, id)
  }
  if (a.startsWith('talk-')) {
    return window.OneiroiTalk.handle(a, id)
  }
  if (a.startsWith('desk-')) {
    return window.OneiroiDesk.handle(a, id, el)
  }
  if (a.startsWith('drive-')) {
    return window.OneiroiDrive.handle(a, id)
  }
  if (a.startsWith('git-')) {
    return window.OneiroiGit.handle(a, id)
  }
  if (a.startsWith('choices-')) {
    return window.OneiroiChoices.handle(a, el)
  }
  if (a === 'meeting-stop') {
    await act('meeting_stop', { key: id })
    await refresh(true)
    return
  }
  if (a.startsWith('repo-')) {
    return window.OneiroiRepos.manageAction(a, id)
  }
  if (a.startsWith('staff-')) {
    return window.OneiroiStaff.handleIntake(a, id, el)
  }
  if (a === 'menu') {
    return $('#sidebar').classList.toggle('shown')
  }
  $('#sidebar').classList.remove('shown')
  if ($('#dialog').open && ['topic', 'mcp'].includes(a)) {
    $('#dialog').close()
  }
  if (a === 'close') {
    return $('#dialog').close()
  }
  if (a === 'addTask') {
    if (document.querySelectorAll('.taskrow').length < 12) {
      $('#taskrows').insertAdjacentHTML('beforeend', taskRow())
    }
    return
  }
  if (a === 'removeTask') {
    return el.closest('.taskrow').remove()
  }
  if (a === 'copy') {
    await navigator.clipboard.writeText($('#config').textContent)
    el.innerText = '已复制'
    return
  }
  if (a === 'view' || a === 'tab' || a === 'topic') {
    window.OneiroiStaff.leaveIntake()
    if (a === 'view') {
      view = id
      if (view === 'room') {
        tab = 'chat'
      }
    }
    if (a === 'topic') {
      const fromBook = view === 'book'
      active = id
      view = 'room'
      tab = fromBook ? 'history' : window.OneiroiDesk.defaultTab(current())
    }
    if (a === 'tab') {
      tab = id
    }
    render()
    window.scrollTo(0, 0)
    return
  }
  if (a === 'mcp') {
    modal(
      '连接独立成员',
      `<p>每个 Agent 只连接一个团队内的一名成员。在对应代码库打开独立会话，避免让多个项目共用同一份全局配置。</p>
      <div class="row"><select id="connectRole" aria-label="岗位">${roleOptions(id || 'pm')}</select>
      <select id="connectClient" aria-label="客户端"><option value="codex">Codex · 仅 MCP</option><option value="standalone">Codex · 模型与 MCP</option><option value="json">Claude Code · JSON</option></select></div>
      <p id="connectScope"></p><small id="profileInfo"></small><pre id="config"></pre>
      ${btn('copy', '复制 MCP 配置', 'outline', '', 'paper')}
      <p>用 my_tasks 确认团队和身份。用 knowledge_search 检索当前方案、代码路径和踩坑记录。通过 artifact_read 阅读任务文件，task_claim 确认接手，完成后用 task_complete 和接手时返回的执行编号回填证据。用 inbox_read 收信，inbox_send 直接联系同事。</p><p>${db.project.allowCodeSearch ? '已启用 code_search，可跨仓检索或指定单个仓库。' : '在「管理仓库」开启授权后，成员就能用 code_search 跨仓查找代码。'}本地同一系统账号下请只接入可信的 Agent。</p>`
    )
    const update = () => mcpConfig($('#connectRole').value)
    $('#connectRole').onchange = $('#connectClient').onchange = update
    update()
    return
  }
  if (a === 'new' && window.OneiroiDrive.auto()) {
    return window.OneiroiDrive.handle('drive-idea')
  }
  if (a === 'new' || a === 'manual-topic') {
    const existingGoal = a === 'manual-topic' ? $('#f-goal').value : ''
    const deps = db.topics.filter((x) => x.status === 'decided')
    modal(
      '新建议题',
      `${field('title', '议题名称', '', 0, '例如，搜索服务是否应该拆分')}${field('goal', '目标、约束和已有证据', existingGoal, 3, '说明要解决的问题，以及哪些结果可以验收。')}
      <label for="engine">组织方式</label><select name="mode" id="engine">${modes()}</select>${window.OneiroiChoices.meeting(true)}
      <fieldset id="manual">${proposalForm()}</fieldset>
      ${deps.length ? `<label>引用生效决策（可选）</label><small>上游暂停时，本议题和任务一起冻结。</small><div>${deps.map((d) => `<label class="option"><input type="checkbox" name="depends" value="${d.id}">${esc(d.title)}</label>`).join('')}</div>` : ''}${warning}`,
      '创建议题',
      async ({ title, goal, mode }, f) => {
        const plan =
          mode === 'manual'
            ? extractPlan(f)
            : {
                reviewers: [Object.keys(db.roles).find((key) => key !== 'pm')],
                tasks: [{ owner: 'pm', title: '明确目标并拆分交付物' }]
              }
        const response = await api({
          action: 'open',
          actor: 'human',
          title,
          goal,
          depends: f.getAll('depends'),
          ...plan
        })
        active = response.id
        view = 'room'
        tab = 'chat'
        window.scrollTo(0, 0)
        if (mode !== 'manual') {
          try {
            await act(
              'meeting',
              { job: 'plan', mode, teamVersion: db.project.teamVersion },
              { id: active, version: 1 }
            )
          } catch (e) {
            toast(`议题已保存。${e.message}`)
          }
        }
      }
    )
    $('#engine').onchange = syncMode
    syncMode()
    return
  }
  if (a === 'revise') {
    return modal(
      `修订提案 · v${t.version + 1}`,
      `<p>旧版评审与证据将归档。新一轮会重新征求意见，依赖原决策的议题会暂停。</p>${field('summary', '新方案与取舍', t.summary, 4)}${proposalForm(t)}`,
      '发起新一轮评审',
      async ({ summary }, f) => {
        await act('revise', { summary, ...extractPlan(f) })
        tab = 'chat'
      }
    )
  }
  if (a === 'pause') {
    return modal(
      '暂停并提出复核',
      `<p>当前决策立即停止生效，所有显式依赖本议题的任务一起冻结。已发出的模型请求可能仍消耗额度。</p>${field('reason', '新证据或失效原因')}`,
      '确认暂停',
      (f) => act('pause', f)
    )
  }
  if (a === 'review') {
    return modal(
      '代录评审意见',
      `<p>仅记录你已经从成员处获得的意见，或用于本地演练。不会调用模型。</p>
    <label>评审成员</label><select name="member">${roleOptions('', t.reviewers)}</select>
    <label>意见</label><select name="verdict"><option value="change">需修改</option><option value="agree">同意</option><option value="unaffected">无影响</option></select>${field('reason', '依据、影响范围与验证方式')}`,
      '记录意见',
      ({ member, reason, verdict }) => act('record_review', { reviewer: member, reason, verdict })
    )
  }
  if (a === 'draft') {
    return modal(
      '记录知识草稿',
      field('body', '适用范围、结论和例外') +
        field('source', '依据或出处', `${t.id} v${t.version}`, 0),
      '保存到知识库',
      (f) => act('draft', f)
    )
  }
  if (a === 'publish') {
    return modal(
      '发布到团队知识库',
      `<p>核对评审结果与适用边界。发布后各成员即可提交任务证据。</p>${field('conclusion', '最终方案', t.minutes?.conclusion || t.summary)}${field('impact', '影响范围与通知对象', t.minutes?.impact || '', 2)}${field('revisit', '出现什么情况要重新讨论', t.minutes?.revisit || '', 2)}`,
      '确认发布',
      async (f) => {
        await act('publish', f)
        toast('已发布到知识库')
      }
    )
  }
  if (a === 'complete') {
    const [key, task] = id.split('/')
    return window.OneiroiDesk.complete(
      db.topics.find((x) => x.id === key),
      task
    )
  }
  if (a === 'meeting') {
    const opts = Object.entries(db.modes).filter(([, ok]) => ok)
    if (!opts.length) {
      return modal(
        '本机尚未安装 CLI',
        '<p>请安装并登录 Codex 或 Claude Code，或用接入 MCP 的 Bot 开展异步评审。</p>'
      )
    }
    const blank = !reviewers(t).length
    return modal(
      '召开单次会议',
      `<p>这次会议整理评审和纪要后会停止。需要 PM 自动修订、安排交付和核验，可在议题中选择「交给 PM 推进」。</p><label>模型服务</label><select name="mode" id="meetingEngine">${opts.map(([m]) => `<option value="${m}">${m === 'codex' ? 'Codex' : 'Claude Code'}</option>`).join('')}</select>
    ${window.OneiroiChoices.meeting(opts[0][0] !== 'codex')}
    <label>会议安排</label><select name="job">
    ${blank ? '<option value="plan">PM 重新拆解，邀请 1–3 位成员评审</option>' : ''}
    <option value="review">按当前分工补齐评审，有异议时交叉回应</option>
    ${!blank ? '<option value="minutes">只让 PM 整理已有讨论</option>' : ''}</select>
    <p>当前邀请 ${t.reviewers.map(role).join('、')}。按原分工开会最多调用 ${t.reviewers.length * 2 + 1} 次模型。重新拆解最多调用 8 次。</p>${warning}`,
      '开始会议',
      (f) => act('meeting', { ...f, teamVersion: db.project.teamVersion })
    )
  }
  if (a === 'walkthrough') {
    await act('walkthrough')
    tab = 'chat'
    await refresh(true)
    window.scrollTo(0, 0)
    toast('示例已修订并复核，可在右上角发布决策')
  }
}
document.addEventListener('click', (e) => {
  const el = e.target.closest('[data-a]')
  if (el) {
    handle(el.dataset.a, el.dataset.id, el).catch((err) => toast(err.message))
  } else if (!e.target.closest('#sidebar')) {
    $('#sidebar').classList.remove('shown')
  }
})
document.addEventListener('submit', async (e) => {
  if (e.target.id !== 'compose') {
    return
  }
  e.preventDefault()
  const t = current(),
    input = $('#body'),
    to = $('#target').value
  try {
    await api({
      action: 'message',
      actor: 'human',
      to,
      body: input.value,
      id: t.id,
      version: t.version
    })
    input.value = ''
    await refresh(true)
    $('#compose')?.scrollIntoView({ block: 'end' })
  } catch (err) {
    toast(err.message)
  }
})
document.addEventListener('input', (e) => {
  if (e.target.id === 'query') {
    filterBook()
  }
  if (e.target.id === 'memberSearch') {
    const term = e.target.value.trim().toLowerCase()
    let visible = 0
    document.querySelectorAll('.employee').forEach((row) => {
      row.hidden = !row.textContent.toLowerCase().includes(term)
      if (!row.hidden) {
        visible++
      }
    })
    $('#visibleCount').textContent = `${visible} 位成员`
  }
})

function assigned(member) {
  const tasks = db.topics.flatMap((t) =>
    t.tasks.filter((x) => x.owner === member && !x.done).map((x) => ({ ...x, topic: t }))
  )
  const reviews = db.topics.filter(
    (t) => t.status === 'review' && t.reviewers.includes(member) && !t.reviews[member]
  )
  const objections = db.topics.filter(
    (t) =>
      t.status === 'review' &&
      (member === 'pm'
        ? reviewers(t).some((v) => v.verdict === 'change')
        : t.reviews[member]?.verdict === 'change')
  )
  const oversight =
    member === 'pm'
      ? db.topics.filter((t) => t.job || t.status !== 'decided' || t.tasks.some((x) => !x.done))
      : []
  return { tasks, reviews, objections, oversight }
}
function organization(overview) {
  const p = db.project
  const jobs = db.topics.flatMap((t) => t.tasks),
    complete = jobs.filter((x) => x.done).length
  const waiting = db.topics.filter((t) => t.status === 'review').length
  const effective = db.topics.filter((t) => t.status === 'decided')
  const members = p.members
    .map((m) => {
      const { tasks, reviews, objections, oversight } = assigned(m.id)
      const activity = window.OneiroiDrive.activity(m.id)
      const live = oversight.find((t) => t.job && t.job.kind !== 'drive')
      const pendingWork = tasks.find((entry) => entry.attempts?.length)
      const waiting = window.OneiroiDesk.memberWait(tasks)
      const followUp =
        oversight.find((x) => x.progress?.question && x.status !== 'paused') ||
        oversight.find((x) => x.job && !x.job.queued) ||
        oversight[0]
      const status =
        activity || live
          ? tag('agree', '运行中')
          : followUp && (!followUp.job || followUp.job.queued)
            ? window.OneiroiDrive.badge(followUp)
            : pendingWork && !pendingWork.topic.job
              ? tag('sample', window.OneiroiDrive.taskState(pendingWork.topic, pendingWork))
              : objections.length
                ? tag('change', m.id === 'pm' ? '待协调' : '有异议')
                : reviews.length
                  ? tag('sample', '待评审')
                  : waiting
                    ? tag('sample', '等待同事')
                    : tasks.length
                      ? tag('agree', '有任务')
                      : followUp
                        ? tag('sample', '团队协作中')
                        : tag('', '暂无待办')
      const headline =
        activity ||
        live?.job.stage ||
        followUp?.title ||
        objections[0]?.title ||
        reviews[0]?.title ||
        waiting ||
        tasks[0]?.title ||
        '暂无当前事项'
      return `<button class="employee" data-a="person" data-id="${esc(m.id)}"><div class="spread"><div class="row">${avatar(m.id)}<div><b>${esc(m.id)}</b><small>${esc(m.role)}</small></div></div>${status}</div><div class="member-explain"><p>${esc(m.scope)}</p>${db.modes.codex ? `<small class="model-tag">${window.OneiroiChoices.label(p.profiles[m.id])}${m.id !== 'pm' && !p.profiles[m.id].managed ? icon('pin') : ''}</small>` : ''}</div>
       <div class="now">${icon(objections.length ? 'room' : 'todo')}<span>${esc(headline)}</span></div></button>`
    })
    .join('')
  return `<div class="overview">
    ${p.sample ? tag('sample', '演示项目') : overview ? '' : `<span class="ref">${esc(p.id)}</span>`}
    <h1>${overview ? esc(p.title) : '团队成员'}</h1>
    ${p.title === p.brief ? '' : window.OneiroiDrive.intro(p.brief)}
    ${window.OneiroiRepos.displayRepos(p)}
    ${overview && !p.sample ? window.OneiroiDesk.overview() : ''}
    ${
      overview
        ? `<div class="metrics">
      ${[
        ['team', '团队成员', p.members.length, 'team'],
        ['room', '待决策', waiting, 'room'],
        ['tasks', '任务交付', `${complete} / ${jobs.length}`, 'tasks'],
        ['book', '生效决策', effective.length, 'book']
      ]
        .map(
          ([k, text, value, i]) =>
            `<button data-a="view" data-id="${k}"><div>${icon(i)}${text}</div><b>${value}</b></button>`
        )
        .join('')}</div>`
        : ''
    }
    ${window.OneiroiChoices.actions(p)}
    ${p.summary ? `<p class="reason">${esc(p.summary)}</p>` : ''}
    ${!overview || p.members.length > 6 ? `<div class="member-filter"><input type="search" id="memberSearch" placeholder="搜索职责、成员 ID 或事项…" aria-label="筛选成员"><small id="visibleCount">${p.members.length} 位成员</small></div>` : ''}
    <div class="employees">${members}</div>
    ${
      overview
        ? `<div class="org-grid"><div><div class="spread"><h2>当前事项</h2>${btn('view', 'PM 跟进 →', 'text', 'pm')}</div>
    ${
      db.topics
        .filter((t) => t.status !== 'decided' || t.tasks.some((x) => !x.done))
        .map(
          (t) =>
            `<button class="org-row" data-a="topic" data-id="${t.id}">${window.OneiroiDrive.badge(t)}<span>${esc(t.title)}</span><small>${t.tasks.filter((x) => x.done).length}/${t.tasks.length} 项交付</small></button>`
        )
        .join('') || '<p class="intro">暂无待办，点击左上角新建议题。</p>'
    }</div>
    <div><div class="spread"><h2>团队知识库</h2>${btn('view', '检索 →', 'text', 'book')}</div>${effective.map((t) => `<button class="org-row" data-a="topic" data-id="${t.id}">${icon('book')}<span>${esc(t.title)}</span><small>v${t.version}</small></button>`).join('') || '<p class="intro">决策通过后自动收录。</p>'}</div></div>`
        : ''
    }
    ${p.references?.length ? `<details class="storage"><summary>组队时的代码摘录 · ${p.references.length}</summary><pre>${esc(p.references.join('\n\n'))}</pre></details>` : ''}
    <details class="storage"><summary>项目目录与上下文</summary><pre>${esc(db.directory)}/
├── project.json           项目目标、仓库、组队记录
├── board.sqlite3          讨论、任务、决策和历史
└── people/
    └── &lt;成员 ID&gt;/
        ├── identity.json  身份与边界
        ├── context.md     私人交接笔记
        └── workspace/     个人交付目录</pre>
    <p>成员共享本项目的议题和生效决策。开启分支开发后，代码在临时副本中处理，提交留在关联仓库的独立分支。个人笔记不会自动发给模型。</p></details>
    </div>`
}
function memberField(m = {}, edit = false, config) {
  const fixed = m.id === 'pm' || (m.id === 'arch' && (!edit || db.project.leadership === 'pm-arch'))
  return `<div class="member-form">
  <div class="row"><input name="mid" aria-label="成员 ID" pattern="[a-z][a-z0-9_\\-]{0,30}" required placeholder="职责 ID，如 dev-api" value="${esc(m.id)}" ${edit || fixed ? 'readonly' : ''}>
  <input name="mrole" aria-label="岗位" required maxlength="64" placeholder="岗位" value="${esc(m.role)}" ${fixed ? 'readonly' : ''}>
  ${fixed ? '' : btn('removeMember', '<span aria-label="移除成员"></span>', '', '', 'close')}</div>
  <textarea name="mscope" required maxlength="1600" rows="2" aria-label="职责" placeholder="长期职责、协作对象与边界。具体分工由 PM 在每项任务中安排">${esc(m.scope)}</textarea>${db.modes.codex ? window.OneiroiChoices.controls(m.id || '', config, 'member') : ''}</div>`
}
function extractMembers(f) {
  return f.getAll('mid').map((id, i) => ({
    id,
    name: id,
    role: f.getAll('mrole')[i],
    scope: f.getAll('mscope')[i]
  }))
}
function teamForm(members, edit = false, config) {
  return `<div id="members">${members.map((m) => memberField(m, edit, config?.[m.id])).join('')}</div>${btn('addMember', '增加成员', 'text', '', 'plus')}`
}
async function switchProject(pid, destination = 'org') {
  window.OneiroiTalk.unsubscribe()
  window.OneiroiStaff.leaveIntake()
  ++requestSerial
  projectId = pid
  active = undefined
  view = destination
  tab = 'chat'
  snapshot = ''
  db = undefined
  localStorage.setItem('oneiroi.project', pid)
  $('#sidebar').classList.remove('shown')
  $('#page').innerHTML = '<div class="empty">正在加载项目…</div>'
  window.scrollTo(0, 0)
  await refresh(true)
}
function projectAction(action, id, el) {
  if (action === 'createProject') {
    return window.OneiroiStaff.setup()
  }
  if (action === 'addMember') {
    return $('#members').insertAdjacentHTML('beforeend', memberField())
  }
  if (action === 'removeMember') {
    return el.closest('.member-form').remove()
  }
  if (action === 'editTeam') {
    return modal(
      '调整团队成员',
      `<p>成员 ID 是持久身份。请先修订分工或完成交付，再调离相关成员。旧笔记与工作区将保留。</p>${teamForm(db.project.members, true, db.project.profiles)}`,
      '保存调整',
      async (_, f) => {
        const members = extractMembers(f)
        await api({
          action: 'project_update',
          actor: 'human',
          members,
          teamVersion: db.project.teamVersion,
          profiles: window.OneiroiChoices.settings(members)
        })
        toast('已更新成员与职责')
      }
    )
  }
  if (action === 'person') {
    const m = db.project.members.find((x) => x.id === id)
    const jobs = assigned(id)
    const mail = db.topics
      .flatMap((t) => t.messages.filter((x) => x.to === id).map((m) => ({ ...m, title: t.title })))
      .slice(-6)
    return modal(
      `${esc(m.id)} · ${esc(m.role)}`,
      `<p>${esc(m.scope)}</p>
      <div class="tags">${tag('sample', `${db.project.id} / ${m.id}`)}${tag('', `${jobs.tasks.length} 项任务`)}${tag('', `${jobs.reviews.length} 项待审`)}</div>
      ${
        db.modes.codex
          ? `<div class="individual-choice"><label>Codex 模型与推理强度</label>${window.OneiroiChoices.controls(m.id, db.project.profiles[m.id])}
      <small>${m.id === 'pm' ? '由你控制，应用于 PM 规划、调配和会议纪要。' : '手动调整后锁定，开启「由 PM 调配」可交还权限。'}</small></div>`
          : ''
      }
      <label>当前事项</label>
      ${[...new Set([...jobs.reviews, ...jobs.objections, ...jobs.oversight, ...jobs.tasks.map((x) => x.topic)])].map((t) => btn('topic', `${esc(t.title)} ↗`, 'text', t.id)).join('') || '<p>暂无待办。</p>'}
      <div class="row memo-actions">${btn('talk-open', '直接对话', 'outline', id, 'room')}${btn('talk-memory', '上下文与记忆', 'outline', id, 'book')}</div>
      <label>议题里发给我的消息</label>${mail.map((x) => entry(x)).join('') || '<p>暂无定向消息。</p>'}
      <label>身份与交付目录</label><pre>${esc(db.directory)}/people/${esc(m.id)}/
identity.json · context.md · workspace/</pre>
      ${btn('mcp', '连接此身份的 MCP', 'outline', id, 'plug')}`,
      db.modes.codex ? '保存模型设置' : '',
      async () => {
        await window.OneiroiChoices.save(window.OneiroiChoices.settings())
        toast('下一次运行使用新设置')
      }
    )
  }
}
document.addEventListener('change', (e) => {
  if (e.target.id === 'pick' && e.target.value) {
    switchProject(e.target.value)
  }
})
window.addEventListener('message', (e) => {
  if (
    location.pathname !== '/native' ||
    e.source !== parent ||
    parent === window ||
    e.data?.type !== 'oneiroi:project'
  ) {
    return
  }
  if (
    e.origin !== 'null' &&
    e.origin !== 'file://' &&
    !/^http:\/\/(localhost|127\.0\.0\.1):\d+$/.test(e.origin)
  ) {
    return
  }
  if (typeof e.data.repo === 'string' && typeof e.data.title === 'string' && !$('#dialog').open) {
    window.OneiroiStaff.chooseRepo(e.data.repo, e.data.title)
  }
})
window.oneiroiOpenRepo = function (path) {
  if (typeof path === 'string' && window.OneiroiRepos.active()) {
    return window.OneiroiRepos.addLocal(path)
  }
  if (typeof path === 'string' && db && !$('#dialog').open) {
    window.OneiroiStaff.chooseRepo(path)
  }
}
