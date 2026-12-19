'use strict'

paths.inbox = 'M3 5h18v14H3zM3 6l9 7 9-7'
pages.inbox = '团队消息'
Object.assign(labels, {
  convene: '召集',
  consult: '短会',
  reply: '回应',
  question: '等你判断',
  started: '开始处理',
  claim: '执行端接手',
  submitted: '提交文件',
  blocked: '待处理',
  check: '核验',
  return: '退回修订',
  search: '检索',
  read: '查阅文件'
})

window.OneiroiDrive = (() => {
  const phases = {
    planning: 'PM 规划中',
    review: '评审进行中',
    working: '正在交付',
    consulting: '短会中',
    checking: '核验中',
    done: '已交付',
    stopped: '已停止',
    blocked: '遇到阻塞',
    external: '待外部验证',
    discussed: '短会结束',
    question: '等你判断'
  }
  const attempts = {
    working: '处理中',
    submitted: '待核验',
    accepted: '已核验',
    claimed: '已接手',
    superseded: '已替代',
    external: '待外部验证',
    blocked: '遇到阻塞',
    revise: '已退回'
  }
  const cost =
    '使用本机 Codex 额度。每次推进最多 24 次模型调用，可随时停止。仅发布团队内部决定，文件写入个人工作区，不运行生成的代码或改动仓库。'
  const toggle = (id, label, checked) =>
    `<label class="toggle"><input id="${id}" type="checkbox" ${checked ? 'checked' : ''}><i></i>${label}</label>`
  const auto = () => db.project.autonomy.autopilot && db.modes.codex
  const open = (t) => t.status === 'review' && !t.job
  const objections = (t) => reviewers(t).filter((r) => r.verdict === 'change').length
  const files = (t) => t.tasks.filter((x) => x.attempts?.some((a) => a.file)).length
  function status(t) {
    if (t.status === 'paused') {
      return '已暂停'
    }
    if (t.job) {
      return t.job.kind === 'drive'
        ? phases[t.progress?.phase] || '运行中'
        : t.job.kind === 'team'
          ? 'PM 调配中'
          : '会议进行中'
    }
    if (t.error) {
      return t.error.includes('已停止') ? '已停止' : '运行中断'
    }
    if (t.status === 'decided' && t.tasks.every((x) => x.done)) {
      return '已交付'
    }
    if (t.progress?.question) {
      return '等你判断'
    }
    if (t.status === 'review') {
      if (objections(t)) {
        return '待修订'
      }
      if (t.canPublish) {
        return '待发布'
      }
      return reviewers(t).length === t.reviewers.length ? '待调整评审人' : '待评审'
    }
    if (t.tasks.some((x) => !x.done && x.attempts?.at(-1)?.state === 'claimed')) {
      return '已接手'
    }
    if (t.tasks.every((x) => x.done || x.attempts?.at(-1)?.state === 'external')) {
      return '待外部验证'
    }
    return phases[t.progress?.phase] || '待执行'
  }
  function badge(t) {
    const label = status(t)
    return tag(
      t.job ? 'sample' : label === '已交付' ? 'agree' : label === '待发布' ? 'review' : 'change',
      label
    )
  }
  function intro(text) {
    const lines = String(text).trim()
    if (lines.length < 200 && lines.split('\n').length < 5) {
      return `<p class="intro">${esc(lines)}</p>`
    }
    return `<details class="goal-summary"><summary>${esc(lines.slice(0, 95))}… <span>完整目标</span></summary><p>${esc(lines)}</p></details>`
  }
  function explanation(t) {
    if (t.status === 'paused') {
      return '与此决定相关的工作已冻结。'
    }
    if (t.job) {
      return t.job.stage
    }
    if (t.progress?.question) {
      return t.progress.question
    }
    if (t.error) {
      return t.error
    }
    if (t.status === 'review') {
      if (objections(t)) {
        return `本轮已结束，${objections(t)} 位成员要求修改。${auto() ? '可让 PM 直接修订并邀请原评审人复核。' : '当前无人运行。授权 PM 后可接着推进。'}`
      }
      if (t.canPublish) {
        return '评审已通过，尚未发布内部决定。'
      }
      return `${reviewers(t).length} / ${t.reviewers.length} 位成员已回应。当前没有会议在运行。`
    }
    const outstanding = t.tasks.filter((x) => !x.done)
    if (!outstanding.length) {
      return '所有任务均已登记交付证据。'
    }
    const taken = outstanding.filter((x) => x.attempts?.at(-1)?.state === 'claimed')
    if (taken.length) {
      return `执行端已接手 ${taken.length} 项任务，等待提交证据。`
    }
    if (outstanding.every((x) => x.attempts?.at(-1)?.state === 'external')) {
      return '已提交材料。仍需执行端运行或提供外部证据，未计为完成。'
    }
    if (t.progress?.phase === 'blocked') {
      return '成员遇到阻塞，请在任务分工中查看具体原因。'
    }
    return `内部决定已生效，还有 ${outstanding.length} 项任务没有交付。`
  }
  function canStart(t) {
    return (
      db.modes.codex &&
      !t.job &&
      t.status !== 'paused' &&
      (open(t) ||
        t.tasks.some(
          (x) => !x.done && !['external', 'claimed'].includes(x.attempts?.at(-1)?.state)
        ))
    )
  }
  function action(t) {
    if (!canStart(t)) {
      return ''
    }
    const title = t.progress?.question ? '答复 PM' : t.progress ? '继续推进' : '交给 PM 推进'
    return btn('drive-start', title, 'primary', t.id, 'pm')
  }
  function briefing(t) {
    const p = t.progress
    const running = t.job && t.job.kind === 'drive'
    const roster = running ? [...new Set(Object.values(p?.active || {}).map((x) => x.role))] : []
    const proof = files(t)
    const activeCall = t.job
      ? `<small>${t.job.pm ? `PM · ${esc(t.job.pm)}` : esc(t.job.mode)} · <time id="runElapsed" data-started="${esc(t.job.started)}"></time>切换页面后继续</small>`
      : ''
    return `<section class="drive-state ${t.job ? 'in-progress' : ''}">
      <div class="drive-line"><div class="drive-text"><b>${t.job ? '<i class="live"></i>' : ''}${esc(explanation(t))}</b>${activeCall}
      ${p ? `<small>${role(p.caller)} 发起 · ${p.used} / ${p.limit} 次调用${roster.length ? ` · 正在处理　${roster.map(role).join('、')}` : ''}${proof ? ` · ${proof} 项有文件` : ''}</small>` : ''}
      </div><div class="drive-actions">${t.job ? btn('meeting-stop', '停止', 'outline', t.job.key, 'stop') : action(t)}
      ${proof && tab !== 'tasks' ? btn('tab', '查看产出', 'outline', 'tasks', 'paper') : ''}</div></div>
      ${!t.job && p?.options?.length && p.question ? `<div class="drive-suggestions">${p.options.map((s, i) => btn('drive-option', esc(s), 'outline', i)).join('')}</div>` : ''}
    </section>`
  }
  function focusPanel() {
    const t =
      db.topics.find((x) => x.progress?.question && x.status !== 'paused') ||
      db.topics.find((x) => x.job) ||
      db.topics.find((x) => x.status !== 'paused' && x.tasks.some((v) => !v.done))
    if (!t || db.project.sample) {
      return ''
    }
    return `<section class="drive-state overview-drive"><div class="drive-line">
      <div class="drive-text"><div class="tags">${badge(t)}<b>${esc(t.title)}</b></div>
      <small>${esc(explanation(t))}</small></div><div class="drive-actions">${action(t)}
      ${btn('topic', '查看进展', 'outline', t.id)}</div></div></section>`
  }
  function activity(member) {
    for (const t of db.topics) {
      if (t.job?.kind === 'drive') {
        const work = Object.values(t.progress?.active || {}).find((a) => a.role === member)
        if (work) {
          return work.stage
        }
      }
    }
    if (db.mail.items.some((m) => m.state === 'waiting' && m.recipient === member)) {
      return '正在答复同事'
    }
    return ''
  }
  function taskState(t, x) {
    const record = x.attempts?.at(-1)
    if (t.status === 'paused') {
      return '已冻结'
    }
    if (x.done) {
      return '已交付'
    }
    if (t.status !== 'decided') {
      return '待决策'
    }
    if (record?.state === 'working' && !t.job) {
      return '已中断'
    }
    return attempts[record?.state] || '待执行'
  }
  function results(t, x) {
    return (x.attempts || [])
      .toReversed()
      .map(
        (a) => `<div class="work-evidence">
      <div class="spread"><small>${esc(a.profile)} · ${stamp({ at: a.started })} · 执行 ${esc(a.id.slice(0, 8))}</small>
      ${a.file ? btn('drive-view', '查看文件', 'outline', `${t.id}/${a.version}/${x.id}/${a.id}`, 'paper') : ''}</div>
      ${a.file ? `<p>${esc(a.file.summary)}</p><small>${esc(a.file.verification)} · ${esc(a.file.format.toUpperCase())} · ${a.file.bytes} B</small>` : ''}
      ${a.detail ? `<small>${esc(a.detail)}</small>` : ''}
      ${a.state === 'external' && t.status === 'decided' && !x.done && a.id === x.attempts.at(-1).id ? btn('mcp', '接入执行端', 'text', x.owner, 'plug') : ''}</div>`
      )
      .join('')
  }
  const additional = new Map()
  function messages() {
    const older = additional.get(projectId)
    const entries = [
      ...new Map([...(older?.items || []), ...db.mail.items].map((m) => [m.id, m])).values()
    ].sort((a, b) => b.seq - a.seq)
    const index = new Map(entries.map((m) => [m.id, m]))
    const incoming = entries.filter((m) => m.kind === 'question' && m.state === 'waiting').length
    const caption = db.project.autonomy.talk
      ? '定向问题会自动唤醒一位收件人，普通同步只投递。'
      : '当前只投递消息。可在「模型与权限」中开启自动答复。'
    return `<div class="mail-page listpage"><div class="spread"><h1>团队消息</h1>${btn('drive-write', '发消息', 'primary', '', 'pen')}</div>
    <p class="intro">不必开会。${caption}你可以查看本团队的所有往来。</p>
    <div class="mail-filters"><span>${incoming ? `${incoming} 条等待答复` : '最近往来'}</span>
    <select id="mailFilter" aria-label="按成员筛选"><option value="">所有成员</option>${roleOptions('')}</select></div>
    <div class="mail-stream">${
      entries
        .map((m) => {
          const target = m.recipient === 'all' ? '全体' : role(m.recipient)
          const label =
            m.state === 'waiting'
              ? '答复中'
              : m.state === 'stopped'
                ? '已停止'
                : m.state === 'failed'
                  ? '未答复'
                  : m.kind === 'answer'
                    ? '答复'
                    : m.kind === 'question'
                      ? '已答复'
                      : '同步'
          return `<article class="letter" data-from="${esc(m.author)}" data-recipient="${esc(m.recipient)}">${avatar(m.author)}<div>
        <div class="tags"><b>${role(m.author)}</b><span>→ ${target}</span>${tag(m.kind === 'answer' ? 'agree' : m.kind === 'question' ? 'review' : 'sample', label)}
        <time>${esc(m.at.slice(5, 16).replace('T', ' '))}</time></div>
        ${m.parent && index.has(m.parent) ? `<div class="reply-ref">${role(m.recipient)} 问　${esc(index.get(m.parent).body.slice(0, 180))}</div>` : ''}
        <p>${esc(m.body)}</p>
        <div class="mail-foot">${m.topic ? btn('topic', `${esc(m.topic)} · v${esc(m.version)}`, 'text', m.topic) : ''}
        ${m.profile && m.kind === 'answer' ? `<small>${esc(m.profile)}</small>` : ''}
        ${m.error ? `<small>${esc(m.error)}</small>` : ''}
        ${m.state === 'waiting' && !m.topic ? btn('drive-stop-chat', '停止答复', 'text', m.id) : ''}
        ${m.author !== 'human' && Object.hasOwn(db.roles, m.author) ? btn('drive-write', `联系 ${role(m.author)}`, 'text', m.author) : ''}</div></div></article>`
        })
        .join('') ||
      '<div class="empty">暂时没有往来。向任一成员提问，或等待同事主动分享进展。</div>'
    }</div>
    <div id="noMail" hidden>当前列表中暂无该成员的消息。</div>
    ${(older?.before ?? db.mail.before) ? btn('drive-older', '更早的消息', 'outline', older?.before ?? db.mail.before) : ''}</div>`
  }
  function filterMail() {
    const value = $('#mailFilter').value
    let count = 0
    document.querySelectorAll('.letter').forEach((item) => {
      item.hidden =
        !!value &&
        item.dataset.recipient !== 'all' &&
        item.dataset.from !== value &&
        item.dataset.recipient !== value
      if (!item.hidden) {
        count++
      }
    })
    $('#noMail').hidden = count > 0 || !value
  }
  document.addEventListener('change', (event) => {
    if (event.target.id === 'mailFilter') {
      filterMail()
    }
  })

  function compose(id) {
    const talk = db.project.autonomy.talk && db.modes.codex
    modal(
      '发消息',
      `<label for="toMember">收件人</label>
      <select id="toMember" name="to">${roleOptions(id || 'pm')}<option value="all">全体成员</option></select>
      ${field('body', '消息', '', 4, '直接说出需要同步的变化，或希望同事回答的问题…')}
      <div class="ask-mode">${toggle('askMember', '请对方答复', talk && !!id)}<small id="replyHint"></small></div>`,
      '发送',
      async ({ to, body }) => {
        await api({ action: 'inbox_send', actor: 'human', body, to, ask: $('#askMember').checked })
        view = 'inbox'
        window.scrollTo(0, 0)
      }
    )
    const update = () => {
      const ask = $('#askMember')
      ask.disabled = !talk || $('#toMember').value === 'all'
      if (ask.disabled) {
        ask.checked = false
      }
      $('#replyHint').textContent = ask.checked
        ? '唤起收件人一次，使用其 Codex 配置和额度。回复将出现在团队消息中。'
        : talk
          ? '只投递，不调用模型。'
          : '团队自动答复未开启。只投递，不调用模型。'
    }
    $('#f-body').maxLength = 3000
    $('#toMember').onchange = $('#askMember').onchange = update
    update()
  }
  async function go(t, answer, version) {
    await api({
      action: 'drive',
      actor: 'human',
      id: t.id,
      version: t.version,
      teamVersion: version,
      answer
    })
    active = t.id
    view = 'room'
    tab = 'chat'
    window.scrollTo(0, 0)
  }
  function start(t, option = '') {
    const settings = db.project.autonomy
    const first = !settings.autopilot
    const question = t.progress?.question
    const summary = question
      ? field('response', esc(question), option, 3, '补充约束，组织安排交给 PM…')
      : `<p>${esc(t.title)}</p><p>PM 将阅读已有分工、消息和每条评审意见。需要修改时由 PM 修订再复核，通过后安排交付并核验。</p>`
    modal(
      first ? '授权 PM 自主推进' : question ? '答复后继续推进' : '继续推进',
      `${summary}
      ${
        first
          ? `<div class="ask-mode"><small>对本团队生效。后续想法交给 PM，相关成员也可按议题召集同事。可在「模型与权限」关闭。</small>
      ${toggle('grantTalk', '允许同事直接提问和自动答复', true)}
      ${db.project.repositories.length ? toggle('grantSource', '允许只读检索仓库，相关代码摘录会发给模型', false) : ''}</div>`
          : ''
      }
      <small>${cost}</small>`,
      first ? '授权并推进' : question ? '答复并继续' : '继续推进',
      async ({ response }) => {
        let v = db.project.teamVersion
        if (first) {
          const saved = await window.OneiroiChoices.save(
            {},
            {
              ...settings,
              autopilot: true,
              talk: $('#grantTalk').checked,
              sources: !!$('#grantSource')?.checked
            }
          )
          v = saved.version
        }
        await go(t, response || '', v)
      }
    )
    if (question) {
      $('#f-response').maxLength = 1600
    }
  }
  function idea() {
    modal(
      '给 PM 一个想法',
      `${field('goal', '你想实现什么？', '', 5, '说出目标或约束，PM 会自己找人协作。')}
       <small>${cost}</small>
       ${btn('manual-topic', '手动分工或关联已有决策', 'text')}`,
      '交给 PM',
      async ({ goal }) => {
        const result = await api({
          action: 'idea',
          actor: 'human',
          goal,
          teamVersion: db.project.teamVersion
        })
        active = result.id
        tab = 'chat'
        view = 'room'
        window.scrollTo(0, 0)
      }
    )
  }
  async function handle(a, id) {
    if (a === 'drive-write') {
      return compose(id)
    }
    if (a === 'drive-idea') {
      return idea()
    }
    if (a === 'drive-start') {
      return start(db.topics.find((x) => x.id === id))
    }
    if (a === 'drive-option') {
      return start(current(), current().progress.options[Number(id)])
    }
    if (a === 'drive-view') {
      const [topic, version, task, attempt] = id.split('/')
      const pid = projectId
      const record = db.topics
        .flatMap((t) => [t, ...t.archive])
        .flatMap((v) => v.tasks)
        .flatMap((x) => x.attempts || [])
        .find((r) => r.id === attempt)
      if (!record?.file) {
        return
      }
      const file = await api({
        action: 'artifact_read',
        actor: 'human',
        id: topic,
        version: Number(version),
        task,
        attempt
      })
      if (projectId !== pid || $('#dialog').open) {
        return
      }
      return modal(
        '交付文件',
        `<div class="tags">${role(record.owner)} · ${esc(record.profile)}</div>
        <p>${esc(record.file.summary)}</p><small>${esc(record.file.verification)}</small>
        <pre class="file-path">${esc(db.directory)}/${esc(record.file.path)}</pre>
        ${btn('drive-copy', '复制内容', 'outline', '', 'paper')}<pre id="workContent">${esc(file.text)}</pre>`
      )
    }
    if (a === 'drive-copy') {
      await navigator.clipboard.writeText($('#workContent').textContent)
      return toast('已复制文件内容')
    }
    if (a === 'drive-stop-chat') {
      await api({ action: 'inbox_stop', id, actor: 'human' })
      return refresh(true)
    }
    if (a === 'drive-older') {
      const pid = projectId
      const next = await api({ action: 'inbox_read', actor: 'human', before: Number(id) })
      if (pid !== projectId || view !== 'inbox') {
        return
      }
      const seen = additional.get(pid)?.items || []
      additional.set(pid, {
        items: [...db.mail.items, ...seen, ...next.items],
        before: next.before
      })
      return refresh(true)
    }
  }
  function topAction() {
    return auto()
      ? btn('drive-idea', '提个想法', 'primary', '', 'plus')
      : btn('new', '新建议题', 'primary', '', 'plus')
  }
  return {
    handle,
    auto,
    toggle,
    topAction,
    action,
    status,
    badge,
    intro,
    briefing,
    focusPanel,
    activity,
    results,
    taskState,
    messages,
    filterMail
  }
})()
