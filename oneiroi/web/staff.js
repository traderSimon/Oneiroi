'use strict'

Object.assign(paths, {
  folder: 'M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2ZM3 10h18',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0ZM15 15l6 6',
  arrow: 'M12 20V4m-7 7 7-7 7 7',
  down: 'm7 10 5 5 5-5',
  back: 'M20 12H4m7 7-7-7 7-7',
  check: 'M4 13l5 5L20 6',
  stop: 'M6 6h12v12H6z',
  retry: 'M3 11a9 9 0 1 1 2.5 7M3 4v7h7',
  file: 'M5 4h6l2 3h6v13H5zM8.5 12h7m-7 3h5',
  pane: 'M3 5h18v14H3zM9 5v14',
  clock: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 7v5l3 2',
  info: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 11v5M12 8v.5',
  pen: 'M20 13v5a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h6m5.4-.4 3 3-9 9-4 .8.9-3.8Z',
  bolt: 'M14 2 4 14h7l-1 8 10-13h-7z',
  branching:
    'M6 4v11a4 4 0 1 0 4 4m-4 0a4 4 0 0 1 4-4h4a4 4 0 0 0 4-4V8M21 5a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
  pm: 'M6 4h12a2 2 0 0 1 2 2v11H9l-5 4V6a2 2 0 0 1 2-2M8 9h8M8 12h5'
})
const macKeys = /Mac|iPhone|iPad/.test(navigator.userAgent)
const countTasks = () =>
  db.topics.reduce(
    (n, t) => n + (t.status === 'decided' ? t.tasks.filter((x) => !x.done).length : 0),
    0
  )

const jobLabels = {
  running: '进行中',
  question: '等你回答',
  ready: '待确认',
  creating: '正在建队',
  failed: '未完成',
  cancelled: '已停止',
  created: '已建立'
}
const engineNames = { codex: 'Codex', claude: 'Claude Code', manual: '手动分工' }
const examples = [
  [
    'dev',
    '做一个新应用',
    '开发一个本地优先的笔记应用。第一版要支持创建、搜索和离线编辑。请先和我确认使用场景，再决定要哪些角色。'
  ],
  [
    'branching',
    '改造现有架构',
    '把订单里的支付逻辑拆成独立模块。先确认改动影响哪些调用方，再比较渐进迁移和一次性切换的代价。'
  ],
  [
    'qa',
    '排查线上问题',
    '同一笔订单偶尔会重复发货。请先确定需要哪些证据，再安排复现、定位和回归验证。'
  ]
]
let intake = null,
  draft = null,
  intakeEpoch = 0,
  sending = false
let pending = null,
  lost = false,
  polling = false,
  replyText = '',
  selectedOption = -1
const isBusy = (j) => j && ['running', 'creating'].includes(j.state)
const activeIntake = 'oneiroi.intake'
const defaultDraft = () => ({
  brief: '',
  title: '',
  repo: '',
  repos: [],
  allowCodeSearch: false,
  references: [],
  mode: db.modes.codex ? 'codex' : db.modes.claude ? 'claude' : 'manual',
  pmProfile: window.OneiroiChoices.fallback(true),
  autonomy: {
    staffing: true,
    tuning: true,
    persistent: false,
    autopilot: true,
    talk: true,
    sources: false,
    branches: false
  },
  auto: true
})
const basename = (p) =>
  String(p)
    .split(/[\\/]/)
    .findLast((part) => part.length > 0) || ''
const idForIntake = () =>
  Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) =>
    b.toString(16).padStart(2, '0')
  ).join('')
const noteError = (err) =>
  /Failed to fetch|Load failed|abort|NetworkError/i.test(err?.message || '')
    ? '与本机服务的连接中断。正在恢复连接，暂时不用重复发送。'
    : err.message || '连接失败，请重试'
function renderSidebar() {
  const folded = $('#sidebar').scrollTop
  const jobs = [...db.intakes]
  if (intake && intake.state !== 'created' && !intake.archived) {
    const i = jobs.findIndex((j) => j.id === intake.id)
    if (i === -1) {
      jobs.unshift(intake)
    } else if (jobs[i].rev <= intake.rev) {
      jobs[i] = intake
    }
  }
  const nav = (k, n, badge = '') =>
    btn(
      'view',
      n + (badge !== '' ? `<small>${badge}</small>` : ''),
      `nav ${view === k ? 'active' : ''}`,
      k,
      k
    )
  const duplicate = db.projects.filter((p) => p.title === db.project.title).length > 1
  const projectName = (p, compact = false) => {
    const same = db.projects.filter((x) => x.title === p.title)
    if (same.length < 2) {
      return esc(p.title)
    }
    const when = p.created?.slice(5, 16).replace('T', ' ')
    const label =
      when && same.filter((x) => x.created?.slice(0, 16) === p.created.slice(0, 16)).length === 1
        ? when
        : p.id.slice(-5)
    return compact
      ? `<span>${esc(p.title)}</span><small>${esc(label)}</small>`
      : `${esc(p.title)} · ${esc(label)}`
  }
  const pendingReplies = db.mail.items.filter((m) => m.state === 'waiting').length
  $('#sidebar').innerHTML =
    `<div class="brand"><img src="/mark.svg" alt="">Oneiroi${btn('staff-pane', '<span class="sr">收起侧栏</span>', 'pane-button', '', 'pane')}</div>
  ${btn('createProject', '新建团队', `nav new-team ${view === 'staff' && !intake ? 'active' : ''}`, '', 'pen')}
  ${jobs.length ? `<div class="sidehead">组队对话</div><div class="draft-list">${jobs.map((j) => btn('staff-resume', `<span>${esc(j.title)}</span><small class="job-${j.state}">${jobLabels[j.state]}</small>`, `nav recent ${intake?.id === j.id && view === 'staff' ? 'active' : ''}`, j.id, 'pm')).join('')}</div>` : ''}
  <div class="sidehead">项目空间</div>
  <div class="project-switch">${icon('folder')}${duplicate ? projectName(db.project, true) : `<span>${esc(db.project.title)}</span>`}${db.project.sample ? '<small>示例</small>' : ''}${icon('down')}
  <select id="pick" aria-label="切换项目"><option disabled value="" selected>切换项目</option>${db.projects.map((p) => `<option value="${esc(p.id)}">${projectName(p)}${p.sample ? ' · 示例' : ''}${p.id === projectId ? ' ✓' : ''}</option>`).join('')}</select></div>
  <nav>${nav('org', '团队总览')}${nav('talk', '直接对话')}${nav('team', '成员与身份', db.project.members.length)}${nav('inbox', '团队消息', pendingReplies || '')}${nav('pm', 'PM 跟进', db.topics.filter((t) => (t.progress?.question || t.error) && t.status !== 'paused').length || '')}${nav('tasks', '任务看板', countTasks() || '')}${nav('book', '知识库')}</nav>
  <div class="sidehead spread">项目记录${btn('new', window.OneiroiDrive.auto() ? '<span class="sr">提个想法</span>' : '<span class="sr">新建议题</span>', '', '', 'plus')}</div>
  <div class="topic-links">${db.topics.map((t) => btn('topic', `<span class="dot ${t.job?.queued ? 'review' : t.error ? 'paused' : t.status}"></span><span class="topic-title">${esc(t.title)}</span>${t.job || t.error || t.progress?.question ? `<small>${esc(window.OneiroiDrive.status(t))}</small>` : ''}`, `nav recent ${view === 'room' && t.id === active ? 'active' : ''}`, t.id)).join('') || btn('new', window.OneiroiDrive.auto() ? '提个想法' : '新建议题', 'nav', '', 'plus')}</div>
  <div class="bottom">${btn('mcp', '连接 MCP', 'nav', '', 'plug')}${nav('guide', '协作指南')}<div class="version row"><i class="dot online"></i><small>本机服务</small> <span>v0.7.0</span></div></div>`
  $('#sidebar').scrollTop = folded
}
function resetIntake() {
  ++intakeEpoch
  lost = sending = polling = false
  intake = null
  replyText = ''
  selectedOption = -1
  pending = null
}
function leaveIntake() {
  if (view !== 'staff') {
    return
  }
  resetIntake()
  localStorage.removeItem(activeIntake)
}
const intakeDestination = (job) => (job.autonomy?.autopilot || job.autonomy?.talk ? 'talk' : 'org')
async function intakeLanding() {
  const id = localStorage.getItem(activeIntake)
  const restore = !localStorage.getItem('oneiroi.project')
  const latest = db.projects.find((p) => p.id !== 'demo')
  const waiting =
    db.intakes.find((j) => j.id === id) ||
    (restore &&
      !id &&
      db.intakes.find(
        (j) =>
          isBusy(j) ||
          (['question', 'ready'].includes(j.state) &&
            (!latest || j.updated > Date.parse(latest.created)))
      ))
  if (waiting || id) {
    try {
      intake = await intakeRequest({ op: 'read', id: waiting?.id || id })
      if (intake.state === 'created' && intake.projectId !== projectId) {
        const completed = intake
        const pid = completed.projectId
        resetIntake()
        localStorage.removeItem(activeIntake)
        await switchProject(pid, intakeDestination(completed))
        return
      }
      if (!intake.archived && intake.state !== 'created') {
        view = 'staff'
        return
      }
      resetIntake()
    } catch {
      localStorage.removeItem(activeIntake)
    }
  }
  if (projectId === 'demo' && restore) {
    if (latest) {
      await switchProject(latest.id)
      return
    }
    view = 'staff'
  }
}
function setup(initial) {
  resetIntake()
  localStorage.removeItem(activeIntake)
  if (initial) {
    draft = { ...defaultDraft(), ...initial }
  }
  draft ||= defaultDraft()
  view = 'staff'
  $('#sidebar').classList.remove('shown')
  render()
  window.scrollTo(0, 0)
  $('#brief')?.focus({ preventScroll: true })
}
function chooseRepo(path, title) {
  if (view !== 'staff' || intake) {
    setup()
  }
  draft ||= defaultDraft()
  if (!window.OneiroiRepos.repoPaths(draft).includes(path)) {
    draft.autonomy.branches = false
    draft.autonomy.sources = false
  }
  draft.repos = [...new Set([...window.OneiroiRepos.repoPaths(draft), path])]
  draft.repo = draft.repos[0]
  if (!draft.title) {
    draft.title = title || basename(path).slice(0, 120)
  }
  renderIntake()
  $('#brief')?.focus({ preventScroll: true })
}
function intakeHeader() {
  const working = isBusy(intake)
  const label = working
    ? '对话在后台继续'
    : intake?.state === 'question'
      ? '等待你的答复'
      : intake?.state === 'ready'
        ? '等待确认'
        : 'PM 组队'
  return `<div class="row">${btn('menu', '<span class="sr">菜单</span>', 'mobile', '', 'menu')}${btn('staff-pane', '<span class="sr">展开侧栏</span>', 'unfold', '', 'pane')}<strong>${esc(intake?.title || '新建团队')}</strong><span class="slash">/</span><span id="intakeState">${label}</span></div>
  <div class="row">${intake && !working ? btn('staff-archive', '收起对话', 'quiet', '', '') : ''}${btn('staff-info', '组队说明', 'quiet', '', 'info')}</div>`
}
function composeProject() {
  draft ||= defaultDraft()
  const d = draft,
    model = d.mode !== 'manual'
  return `<section class="intake welcome">
  <div class="greeting"><img alt="" src="/mark.svg"><h1>我们要做什么项目？</h1></div>
  <form id="intakeForm" class="briefbox">
    <input id="title" name="title" maxlength="120" aria-label="项目名称" placeholder="项目名称（选填）" value="${esc(d.title)}" autocomplete="off">
    <textarea id="brief" required maxlength="6000" aria-label="项目需求" placeholder="和 PM 说说你想做什么，有哪些约束，怎样算做好了…" rows="3">${esc(d.brief)}</textarea>
    <div class="reference-list">${d.references.map((r, i) => btn('staff-unref', `<span>${esc(r.split('\n')[0])}</span>${icon('close')}`, 'chip', i, 'dev')).join('')}</div>
    <div class="briefbar"><div class="row">
    ${d.repo ? `<div class="repo-chip">${btn('staff-repo', `<span>${esc(d.repos.length > 1 ? `${d.repos.length} 个仓库` : basename(d.repo))}</span>`, '', '', 'folder')}${btn('staff-unrepo', '<span class="sr">移除仓库</span>', '', '', 'close')}</div>${btn('staff-cite', d.repos.length > 1 ? '跨仓检索' : '检索代码', 'quiet', '', 'search')}` : btn('staff-repo', '添加仓库', 'quiet', '', 'folder')}
    </div>
    <div class="row send-group">
      <label class="bare-select"><span>${d.mode === 'codex' ? '引擎 · Codex' : engineNames[d.mode]}</span>${icon('down')}<select id="staffMode" aria-label="组队方式">${Object.entries(
        engineNames
      )
        .map(
          ([k, v]) =>
            `<option value="${k}" ${d.mode === k ? 'selected' : ''} ${k !== 'manual' && !db.modes[k] ? 'disabled' : ''}>${v}${k !== 'manual' && !db.modes[k] ? ' · 未安装' : ''}</option>`
        )
        .join('')}</select></label>
      <button id="startStaff" type="submit" class="round-send" aria-label="${model ? '让 PM 组队' : '手动分工'}" title="发送 ${macKeys ? '⌘' : 'Ctrl+'} Enter" ${d.brief.trim() ? '' : 'disabled'}>${icon('arrow')}</button>
    </div></div>
    ${d.mode === 'codex' ? window.OneiroiChoices.controls('pm', d.pmProfile, 'draft') : ''}
  </form>
  ${d.repo && d.mode === 'codex' ? window.OneiroiDesk.intakeMode(d) : ''}
  <div class="preferences">${model ? `<label class="toggle"><input id="direct" type="checkbox" ${d.auto ? 'checked' : ''}><i></i>自动建队</label>${d.mode === 'codex' ? window.OneiroiDrive.toggle('automatic', 'PM 自主推进', d.autonomy.autopilot) : ''}<span id="directHelp">${d.auto ? (d.autonomy.autopilot && d.mode === 'codex' ? '建队后自动协作 · 最多 24 次调用' : 'PM 有疑问时会先问你') : '先看分工，确认后再建队'}</span>` : '<span>手动设置岗位和交付内容，不调用模型。</span>'}
  <span class="keyhint">${macKeys ? '⌘' : 'Ctrl+'} ↵ 发送</span></div>
  ${d.repo ? `<div class="privacy">${icon('info')}<span>${model ? 'PM 将收到项目说明、仓库名和目录概览。' : '手动组队。'}${d.references.length ? '已选摘录会供 PM 和后续会议使用。' : ''}${d.allowCodeSearch ? '已允许 MCP 成员检索代码。' : '成员的 MCP 代码检索已关闭。'}${d.mode === 'codex' && d.autonomy.branches ? `已开启分支开发。${window.OneiroiGit.notice}` : ''}</span></div>` : ''}
  <div class="ideas">${!d.repo && d.mode === 'codex' ? btn('staff-trial', '试用双仓回测', 'idea', '', 'team') : ''}${examples.map(([ico, name], n) => btn('staff-example', name, 'idea', n, ico)).join('')}</div>
  <div class="inlineError" role="alert" hidden></div>
  </section>`
}
function elapsed(ms) {
  const s = Math.max(0, Math.floor(ms / 1000))
  return s < 60 ? `${s} 秒` : `${Math.floor(s / 60)} 分 ${s % 60} 秒`
}
function progress(j) {
  const last = j.events.at(-1),
    busy = isBusy(j)
  return `<details class="milestones" ${$('#page .milestones')?.open ? 'open' : ''}><summary><span class="row"><i class="${busy ? 'live' : 'past'}"></i><span>${busy ? esc(last.message) : '查看组队过程'}</span>
  <time id="jobClock">${elapsed((busy ? Date.now() : j.updated) - j.started)}</time>${icon('down')}</span></summary>
  <ol>${j.events.map((e) => `<li><time>${new Date(e.at).toLocaleTimeString('zh-CN', { hour12: false })}</time>${esc(e.message)}</li>`).join('')}</ol></details>`
}
function pmCaption(turn = intake) {
  const mode = turn.mode || intake.mode
  return `<div class="pm-byline"><img src="/mark.svg" alt=""><b>PM</b><small>${engineNames[mode]}${mode === 'codex' && turn.pmProfile ? ` · ${window.OneiroiChoices.label(turn.pmProfile)}` : ''}</small></div>`
}
function followupControls(settings) {
  if (intake.mode !== 'codex') {
    return ''
  }
  return window.OneiroiChoices.controls('pm', settings || intake.pmProfile, 'followup')
}
function followupProfile() {
  const picker = $('#page .run-choice[data-scope="followup"]')
  return picker ? window.OneiroiChoices.read(picker) : undefined
}
function restoredPrompt(label, answer) {
  return `<div class="you">${label ? `<small>${esc(label)}</small>` : ''}<p>${esc(answer)}</p></div>`
}
function questionView(q, settings) {
  return `<h2>${esc(q.question)}</h2><p>${esc(q.summary)}</p>
    <div class="suggestions">${q.options.map((txt, i) => btn('staff-pick', `<b>${i + 1}</b><span>${esc(txt)}</span>${i === selectedOption ? icon('check') : ''}`, `answer-option ${i === selectedOption ? 'chosen' : ''}`, i)).join('')}</div>
    <form id="answerForm" class="briefbox compact">
    <textarea id="reply" aria-label="回复 PM" rows="2" maxlength="1200" placeholder="点选上面的建议，或直接写下你的回答…" required>${esc(replyText)}</textarea>
    ${followupControls(settings)}
    <div class="spread">${btn('staff-decide', '交给 PM 决定', 'quiet', '', 'bolt')}<button class="round-send" aria-label="发送回答" ${replyText.trim() ? '' : 'disabled'}>${icon('arrow')}</button></div></form>`
}
function planView(j) {
  const p = j.plan
  return `<h2>${j.mode === 'manual' ? '配置项目成员' : `建议由 PM 和 ${p.members.length} 名成员协作`}</h2>
  <p>${esc(p.summary)}</p>
  <div class="roster-preview">${p.members.map((m) => `<div>${avatar(m.id)}<div><b>${esc(m.id)}</b><small>${esc(m.role)}${j.mode === 'codex' ? ` · ${window.OneiroiChoices.label(p.profiles?.[m.id])}` : ''}</small><p>${esc(m.scope)}</p></div></div>`).join('')}</div>
  <div class="kickoff"><b>启动议题</b><p>${esc(p.kickoff)}</p></div>
  <div class="actions">${btn('staff-accept', '确认并建队', 'primary', '', 'check')}${btn('staff-editTeam', '调整分工', 'outline', '', 'edit')}${btn('staff-edit', '修改需求', 'quiet')}</div>`
}
function resultView(j) {
  if (j.state === 'question') {
    return questionView(j.question)
  }
  if (j.state === 'ready') {
    return planView(j)
  }
  if (j.state === 'created') {
    return `<h2>团队已建立</h2>${btn('staff-open', '进入项目', 'primary')}`
  }
  if (j.state === 'cancelled' || j.state === 'failed') {
    return `<section class="failure"><h2>${j.state === 'failed' ? '组队没有完成' : '已停止组队'}</h2>
    <p>${esc(j.error || '需求和补充回答都还在，可以继续组队。')}</p>
    ${followupControls()}
    <div class="actions">${btn('staff-retry', '重新尝试', 'primary', '', 'retry')}${btn('staff-edit', '修改需求', 'outline', '', 'edit')}${j.mode !== 'manual' ? btn('staff-manual', '改为手动分工', 'quiet') : ''}</div></section>`
  }
  return `<div class="waitline"><div><span id="waitingMessage" role="status">${j.state === 'creating' ? '正在建立项目空间' : '你可以切换到其他页面，回来后继续。'}</span><small id="connected"></small></div>
  ${j.state === 'running' ? btn('staff-stop', '停止', 'outline', '', 'stop') : ''}</div>`
}
function renderIntake() {
  $('#bar').innerHTML = intakeHeader()
  if (!intake) {
    $('#page').innerHTML = composeProject()
    growBrief()
    return
  }
  const j = intake
  $('#page').innerHTML = `<section class="intake thread">
    ${restoredPrompt(j.repo ? window.OneiroiRepos.repoPaths(j).map(basename).join(' · ') + (j.references.length ? ` · ${j.references.length} 段代码` : '') : '', j.brief)}
    ${j.replies.map((p) => `${pmCaption(p)}<h3>${esc(p.question)}</h3><p>${esc(p.summary)}</p>${restoredPrompt('', p.answer)}`).join('')}
    ${pmCaption()}${progress(j)}<div class="response">${resultView(j)}</div>
    <div class="inlineError" role="alert" hidden></div></section>`
  tick()
}

let lastSuccess = 0
function tick() {
  window.OneiroiDrive.updateClocks()
  if (view !== 'staff' || !isBusy(intake) || !$('#jobClock')) {
    return
  }
  const age = Date.now() - intake.started,
    last = intake.events.at(-1)
  $('#jobClock').textContent = elapsed(age)
  const disconnected = lost || (!document.hidden && lastSuccess && Date.now() - lastSuccess > 5500)
  $('#connected').textContent = disconnected
    ? '本机服务暂时失联 · 正在恢复连接'
    : '本机服务在线 · 状态每秒更新'
  $('#connected').classList.toggle('bad', !!disconnected)
  if (disconnected) {
    $('#waitingMessage').textContent = 'PM 可能仍在工作，请勿重复提交。'
  } else if (intake.state === 'creating') {
    $('#waitingMessage').textContent = '正在建立项目空间'
  } else if (last.phase === 'reconnect') {
    $('#waitingMessage').textContent = '模型连接中断，正在重试。你也可以停止后切换到手动分工。'
  } else if (age > 60000) {
    $('#waitingMessage').textContent = '模型还没有返回。可检查网络和登录状态，或停止后重试。'
  } else if (age > 18000) {
    $('#waitingMessage').textContent = '仍在等待模型返回意见。需求已保存在本机，可以先做其他事。'
  }
}
function growBrief() {
  const el = $('#brief')
  if (!el) {
    return
  }
  el.rows = Math.min(
    11,
    Math.max(3, el.value.split('\n').length + Math.floor(el.value.length / 55))
  )
  $('#startStaff').disabled = !el.value.trim() || sending
}
function showProblem(message) {
  const err = $('.inlineError')
  if (!err) {
    return
  }
  err.textContent = message || ''
  err.hidden = !message
  if (lost && message) {
    err.insertAdjacentHTML('beforeend', btn('staff-reconnect', '恢复连接', 'text', '', 'retry'))
  }
}
async function intakeRequest(params) {
  const control = new AbortController()
  const timer = setTimeout(() => control.abort(), 8500)
  try {
    const response = await api({ action: 'staffing', actor: 'human', ...params }, control.signal)
    if (!response.job) {
      throw new Error('本地服务版本过旧。请退出旧版 Oneiroi 后重新启动。')
    }
    return response.job
  } finally {
    clearTimeout(timer)
  }
}
function setControls(enabled) {
  document
    .querySelectorAll('.intake button,.intake textarea,.intake input,.intake select')
    .forEach((el) => {
      if (!enabled && !el.disabled) {
        el.dataset.busy = '1'
        el.disabled = true
      } else if (enabled && el.dataset.busy) {
        delete el.dataset.busy
        el.disabled = false
      }
    })
}
async function updateIntake(params, quiet = false) {
  const epoch = intakeEpoch
  if (sending || (quiet && polling)) {
    return
  }
  if (quiet) {
    polling = true
  } else {
    sending = true
    pending = params
    setControls(false)
  }
  try {
    const next = await intakeRequest(params)
    if (epoch !== intakeEpoch || view !== 'staff') {
      return
    }
    if (quiet && sending) {
      return
    }
    lastSuccess = Date.now()
    window.OneiroiDrive.connected()
    lost = false
    if (!quiet) {
      pending = null
    }
    showProblem('')
    if (next.archived) {
      db.intakes = db.intakes.filter((j) => j.id !== next.id)
      setup()
      await refresh()
      return
    }
    if (intake?.id === next.id && next.rev <= intake.rev && quiet) {
      tick()
      return
    }
    if (params.op === 'start') {
      draft = null
    }
    const previous = intake?.state
    intake = next
    localStorage.setItem(activeIntake, next.id)
    if (previous !== next.state || (params.op === 'read' && !quiet)) {
      replyText = ''
      selectedOption = -1
    }
    if (next.state === 'created') {
      await switchProject(next.projectId, intakeDestination(next))
      toast(
        next.autonomy?.autopilot ? '团队已建立，PM 已接到首轮任务' : '团队已建立，PM 已创建启动议题'
      )
      return
    }
    renderSidebar()
    renderIntake()
    if (!quiet || previous !== next.state) {
      if (params.op === 'start' || (params.op === 'read' && !quiet)) {
        window.scrollTo(0, 0)
      }
      if (next.replies.length || !['running', 'creating'].includes(next.state)) {
        $('.response')?.scrollIntoView({ block: 'nearest' })
      }
    }
  } catch (err) {
    if (epoch !== intakeEpoch || view !== 'staff') {
      return
    }
    const message = noteError(err)
    lost = message.startsWith('与本机')
    if (!lost) {
      pending = null
    }
    if (!quiet || !lost) {
      showProblem(message)
    }
    if (quiet && !lost && message.includes('授权失败')) {
      showProblem('本机服务已重新启动。请刷新页面以恢复这次对话。')
    }
    if (!quiet && !lost) {
      throw err
    }
  } finally {
    if (epoch === intakeEpoch) {
      if (quiet) {
        polling = false
      } else {
        sending = false
        setControls(true)
        growBrief()
      }
    }
  }
}
function sendAction(op, extra = {}) {
  if ((op === 'answer' || op === 'retry') && extra.mode !== 'manual') {
    extra = { ...extra, pmProfile: followupProfile() }
  }
  return updateIntake({ op, id: intake.id, rev: intake.rev, attempt: intake.attempt, ...extra })
}
function pollIntake() {
  if (view !== 'staff' || sending || polling || !db) {
    return
  }
  if (pending && lost) {
    updateIntake(pending).catch(() => {})
    return
  }
  if (isBusy(intake)) {
    updateIntake({ op: 'read', id: intake.id }, true)
  }
}
function openSearch(attach) {
  const repos = window.OneiroiRepos.repoPaths(attach ? draft : db.project)
  modal(
    attach ? '检索并引用代码' : '在当前仓库检索',
    `<small>${esc(repos.map(basename).join(' · '))}</small><p>仅在本机查找 Git 已跟踪的常见源码和 Markdown 文件。${attach ? '点击引用前，请核对片段中没有密钥或隐私。' : '检索结果不会自动发给成员。'}</p>
    <div class="row"><input type="search" id="codeQuery" placeholder="搜索文件名、函数或关键字" maxlength="120" required aria-label="代码关键词">${btn('staff-search', '检索', 'primary', attach ? 'cite' : 'read', 'search')}</div>
    <div id="results" aria-live="polite"></div>`
  )
  $('#codeQuery').onkeydown = (e) => {
    if (e.key === 'Enter' && !e.isComposing) {
      e.preventDefault()
      $('#dialog [data-a="staff-search"]').click()
    }
  }
  $('#codeQuery').focus()
}
async function searchSource(attach, el) {
  const query = $('#codeQuery').value.trim()
  if (!query) {
    return $('#codeQuery').focus()
  }
  const results = $('#results')
  const repos = window.OneiroiRepos.repoPaths(attach ? draft : db.project)
  el.disabled = true
  results.textContent = '正在本机检索…'
  try {
    const res = await api({ action: 'code_search', query, repos, actor: 'human' })
    if (!results.isConnected) {
      return
    }
    results.innerHTML = `<small>已检索 ${res.repositories.length} 个仓库中的 ${res.scanned} 个源文件，${res.matches.length} 处匹配${res.truncated ? ' · 部分内容未检索或结果已截断' : ''}</small>${res.matches
      .map((m) => {
        const ref = `${m.repository}/${m.path}:${m.line}\n${m.text}`
        return `<div class="hit"><div class="spread"><b>${esc(m.repository)}/${esc(m.path)}:${m.line}</b>${attach ? btn('staff-reference', draft.references.includes(ref) ? '已引用' : '引用', 'text', '', 'plus', draft.references.includes(ref)) : ''}</div><pre>${esc(m.text)}</pre></div>`
      })
      .join('')}`
  } catch (e) {
    results.textContent = noteError(e)
  } finally {
    el.disabled = false
  }
}
function editPlan() {
  const plan = intake.plan
  modal(
    '调整分工',
    `<p>PM 兼任技术负责人，架构师负责独立把关。用能说明分工的英文标识区分成员，例如 dev、dev-api、qa。每位成员只属于本团队。</p>
  ${teamForm(plan.members, false, plan.profiles)}${field('kickoff', '启动议题', plan.kickoff)}`,
    '保存并建队',
    async (data, f) => {
      const members = extractMembers(f)
      await sendAction('accept', {
        members,
        profiles: window.OneiroiChoices.settings(members),
        kickoff: data.kickoff
      })
    }
  )
}
async function handleIntake(a, id, el) {
  if (a === 'staff-pane') {
    if (window.innerWidth <= 940) {
      $('#sidebar').classList.remove('shown')
    } else {
      document.body.classList.toggle('collapsed')
    }
    return
  }
  $('#sidebar').classList.remove('shown')
  if (a === 'staff-info') {
    return modal(
      'PM 怎么组队？',
      `<p>写下目标、限制和验收条件。PM 根据交付物确定人数与职责。如果关键信息会影响分工，PM 最多提两次问题。你可以直接回答，也可以让 PM 决定。</p><p>默认由 PM 直接建队，关闭“自动建队”就能先看建议、增删岗位。开启自主推进后，PM 会直接安排工作。只有授权本地分支开发才会改动代码并提交到独立分支。</p>
  <p>Codex 的型号与强度可分别选择。持续模式会持续处理这一次请求，直到完成或停止。切换页面后仍可运行，退出应用会中断。PM 权限决定能否补人、调离空闲成员或替员工配置模型。手动更改员工配置会锁定该岗位。</p><p>模型使用本机 CLI 登录和额度。每轮发送项目目标、问答、受跟踪目录概览和你选取的代码片段。若不希望使用模型，请选择手动分工。</p><p>每次建队都会建立独立身份、工作区与成员连接。即使都有 dev，两个团队的工作记录也分开。</p>`
    )
  }
  if (a === 'staff-resume') {
    resetIntake()
    view = 'staff'
    render()
    return updateIntake({ op: 'read', id })
  }
  if (a === 'staff-reconnect') {
    return pending ? updateIntake(pending) : pollIntake()
  }
  if (a === 'staff-trial') {
    if (draft.brief.trim() || draft.repo || draft.references.length) {
      return toast('为保留当前内容，请在空白的新建团队页试用')
    }
    const initial = draft
    return modal(
      '试用双仓回测',
      `<p>让 PM 组织团队，分别开发回测引擎和风险报表，再把两个仓库接起来验证。</p>
      <p>会在本机 Oneiroi 数据目录下新建两个独立 Git 仓库。样例只含 8 天合成价格，不连接交易系统。</p>
      <small>准备样例不调用模型。发送前可调整权限和配置。点击「让 PM 组队」才会使用 Codex 额度，并按所选权限在样例分支上开发。</small>`,
      '准备本地样例',
      async () => {
        const result = await api({ action: 'backtest_sample', actor: 'human' })
        if (draft !== initial || draft.brief.trim() || draft.repo || view !== 'staff' || intake) {
          throw new Error('草稿已变动，未覆盖当前内容。样例留在本机 samples 目录。')
        }
        Object.assign(draft, {
          title: draft.title.trim() || result.title,
          brief: result.brief,
          repos: result.repos,
          repo: result.repos[0]
        })
        draft.autonomy.branches = draft.autonomy.autopilot
        renderIntake()
        toast('已准备 market-engine 和 risk-report，确认设置后发送')
      }
    )
  }
  if (a === 'staff-example') {
    const text = examples[Number(id)][2]
    draft.brief = (draft.brief.trim() ? `${draft.brief.trim()}\n` : '') + text
    $('#brief').value = draft.brief
    growBrief()
    $('#brief').focus()
    return
  }
  if (a === 'staff-repo' || a === 'staff-manage') {
    return window.OneiroiRepos.manager(id === 'project')
  }
  if (a === 'staff-unrepo') {
    draft.repo = ''
    draft.repos = []
    draft.references = []
    draft.allowCodeSearch = false
    draft.autonomy.sources = false
    draft.autonomy.branches = false
    return renderIntake()
  }
  if (a === 'staff-cite' || a === 'staff-browse') {
    return openSearch(a === 'staff-cite')
  }
  if (a === 'staff-search') {
    return searchSource(id === 'cite', el)
  }
  if (a === 'staff-reference') {
    if (draft.references.length >= 5) {
      $('#err').hidden = false
      $('#err').textContent = '最多选 5 段，请先移除一段。'
      return
    }
    const h = el.closest('.hit')
    draft.references.push(
      `${h.querySelector('b').textContent}\n${h.querySelector('pre').textContent}`
    )
    el.textContent = '已引用'
    el.disabled = true
    renderIntake()
    return
  }
  if (a === 'staff-unref') {
    draft.references.splice(Number(id), 1)
    return renderIntake()
  }
  if (a === 'staff-pick') {
    selectedOption = Number(id)
    replyText = intake.question.options[selectedOption]
    $('.response').innerHTML = questionView(intake.question, followupProfile())
    $('#reply').focus()
    return
  }
  if (a === 'staff-decide') {
    return sendAction('answer', { decide: true })
  }
  if (a === 'staff-archive') {
    return sendAction('archive')
  }
  if (a === 'staff-stop') {
    return sendAction('cancel')
  }
  if (a === 'staff-retry') {
    return sendAction('retry')
  }
  if (a === 'staff-manual') {
    return sendAction('retry', { mode: 'manual' })
  }
  if (a === 'staff-accept') {
    return sendAction('accept')
  }
  if (a === 'staff-editTeam') {
    return editPlan()
  }
  if (a === 'staff-open') {
    return switchProject(intake.projectId)
  }
  if (a === 'staff-edit') {
    const { title, brief, mode, repo, replies, references, auto, allowCodeSearch } = intake
    const more = replies.map((r) => `${r.question}\n${r.answer}`)
    return setup({
      title,
      brief: [brief, ...more].join('\n\n'),
      mode,
      pmProfile: intake.pmProfile || window.OneiroiChoices.fallback(true),
      autonomy: intake.autonomy || { staffing: false, tuning: false, persistent: false },
      repo,
      repos: window.OneiroiRepos.repoPaths(intake),
      references,
      auto,
      allowCodeSearch
    })
  }
}
document.addEventListener('input', (e) => {
  if (e.target.id === 'brief') {
    draft.brief = e.target.value
    growBrief()
  }
  if (e.target.id === 'title') {
    draft.title = e.target.value
  }
  if (e.target.id === 'reply') {
    replyText = e.target.value
    $('#answerForm .round-send').disabled = !replyText.trim()
    if (intake.question.options[selectedOption] !== replyText) {
      selectedOption = -1
      $('.answer-option.chosen svg')?.remove()
      $('.answer-option.chosen')?.classList.remove('chosen')
    }
  }
})
document.addEventListener('change', (e) => {
  if (e.target.id === 'staffMode') {
    draft.mode = e.target.value
    renderIntake()
  }
  if (e.target.id === 'direct' || e.target.id === 'automatic') {
    if (e.target.id === 'direct') {
      draft.auto = e.target.checked
    } else {
      draft.autonomy.autopilot = e.target.checked
      if (!e.target.checked) {
        draft.autonomy.sources = false
        draft.autonomy.branches = false
      }
      renderIntake()
      $('#automatic')?.focus({ preventScroll: true })
      return
    }
    $('#directHelp').textContent = draft.auto
      ? draft.mode === 'codex' && draft.autonomy.autopilot
        ? '建队后自动协作 · 最多 24 次调用'
        : 'PM 有疑问时会先问你'
      : '先看分工，确认后再建队'
  }
})
document.addEventListener('keydown', (e) => {
  if (e.isComposing || $('#dialog').open || view !== 'staff') {
    return
  }
  if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
    e.preventDefault()
    const form = $('#intakeForm') || $('#answerForm')
    if (form && !form.querySelector('.round-send').disabled) {
      form.requestSubmit()
    }
  }
})
document.addEventListener('submit', async (e) => {
  if (!['intakeForm', 'answerForm'].includes(e.target.id)) {
    return
  }
  e.preventDefault()
  if (sending) {
    return
  }
  try {
    if (e.target.id === 'answerForm') {
      await sendAction('answer', { answer: replyText })
    } else {
      const title =
        draft.title.trim() ||
        draft.brief
          .trim()
          .split(/[\n。！？]/)[0]
          .slice(0, 28) ||
        '新项目'
      await updateIntake({ ...draft, id: idForIntake(), op: 'start', title })
    }
  } catch (err) {
    showProblem(noteError(err))
  }
})
window.OneiroiStaff = Object.freeze({
  intakeLanding,
  renderSidebar,
  renderIntake,
  handleIntake,
  leaveIntake,
  setup,
  chooseRepo
})

refresh(true)
setInterval(() => {
  tick()
  pollIntake()
}, 1000)
setInterval(() => {
  const activeWork =
    db?.topics.some((t) => t.job) ||
    db?.mail.items.some((m) => m.state === 'waiting') ||
    db?.intakes.some(isBusy)
  if ((!document.hidden || activeWork || !db) && (!lost || !isBusy(intake))) {
    refresh()
  }
}, 3200)
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) {
    lastSuccess = 0
    pollIntake()
    refresh()
  }
})
