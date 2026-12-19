'use strict'

paths.talk = paths.room
pages.talk = '直接对话'

window.OneiroiTalk = (() => {
  const selected = new Map()
  const drafts = new Map()
  const history = new Map()
  const sending = new Set()
  const peer = () => {
    const prior = selected.get(projectId) || localStorage.getItem(`oneiroi.peer.${projectId}`)
    return db?.roles && Object.hasOwn(db.roles, prior) ? prior : 'pm'
  }
  const key = () => `${projectId}/${peer()}`
  const awake = () => db.modes.codex && db.project.autonomy.talk
  const thread = () => (db.thread?.peer === peer() ? db.thread : null)
  const prompts = (id) =>
    id === 'pm'
      ? ['现在谁在做什么，谁在等谁？', '有什么需要我决定？', '有哪些提交和复测结果？']
      : ['你的进度和交付证据是什么？', '目前在等谁，需要我做什么？']
  let composing = false
  let forceEnd = false

  function entries() {
    const t = thread()
    const previous = history.get(key())
    const current =
      t?.items ||
      db.mail.items.filter(
        (m) =>
          (m.author === 'human' && m.recipient === peer()) ||
          (m.author === peer() && m.recipient === 'human')
      )
    const unique = new Map([...(previous?.items || []), ...current].map((m) => [m.id, m]))
    return [...unique.values()].sort((a, b) => a.seq - b.seq)
  }

  const modes = new Map()
  const expanded = new Set()
  const drive = () => window.OneiroiDrive
  const actorTasks = (t, id) => t.tasks.filter((x) => id === 'pm' || x.owner === id)
  const summaryKey = (t) => `${key()}/${t.id}`
  const jobTitle = (id, title) => (id === 'pm' ? title?.replace(/^PM\s*(兼\s*)?/i, '') : title)
  const formatTime = (at) => esc(at?.slice(5, 16).replace('T', ' '))
  const prose = (body) =>
    esc(body)
      .replace(/`([^`\n]{1,180})`/g, '<code>$1</code>')
      .replace(/\*\*([^\n*]{1,150})\*\*/g, '<strong>$1</strong>')
  let watch = null
  let panel = false
  let reconnect

  function unsubscribe() {
    watch?.control.abort()
    watch = null
    clearTimeout(reconnect)
  }
  function paint(stream) {
    const node = $('#liveReply')
    if (!node || stream !== watch || node.dataset.question !== stream.id) {
      return
    }
    const log = $('#conversation')
    const pinned = log.scrollHeight - log.scrollTop - log.clientHeight < 54
    const body = node.querySelector('p')
    body.textContent = stream.text
    body.hidden = !stream.text
    node.querySelector('[data-live-stage]').textContent = stream.stage
    if (pinned) {
      log.scrollTop = log.scrollHeight
    }
  }
  async function follow(stream) {
    while (stream === watch && view === 'talk' && stream.thread === key()) {
      try {
        const next = await api(
          {
            action: 'inbox_stream',
            id: stream.id,
            peer: stream.peer,
            actor: 'human',
            since: stream.seq
          },
          stream.control.signal
        )
        if (stream !== watch || stream.thread !== key()) {
          return
        }
        if (next.done) {
          watch = null
          await refresh()
          return
        }
        Object.assign(stream, next)
        paint(stream)
      } catch {
        if (stream !== watch || stream.control.signal.aborted) {
          return
        }
        stream.stage = '连接中断，正在恢复对话'
        paint(stream)
        reconnect = setTimeout(() => follow(stream), 1500)
        return
      }
    }
  }
  function listen() {
    const id = $('#liveReply')?.dataset.question
    if (!id) {
      return unsubscribe()
    }
    if (watch?.id === id && watch.thread === key()) {
      paint(watch)
      return
    }
    unsubscribe()
    watch = {
      id,
      peer: peer(),
      thread: key(),
      control: new AbortController(),
      seq: -1,
      stage: '已发送，正在连接',
      text: ''
    }
    follow(watch)
  }

  function item(m) {
    const mine = m.author === 'human'
    const failed = ['failed', 'stopped'].includes(m.state)
    const pending = m.state === 'waiting'
    const status = failed
      ? `${esc(m.error || '未收到答复')} ${btn('talk-retry', '重新编辑', 'text', m.id)}`
      : mine
        ? m.kind === 'question'
          ? pending
            ? '已发送'
            : '已答复'
          : '已留言'
        : esc(m.profile)
    const who = !mine
      ? `<div class="reply-by">${avatar(m.author)}<b>${role(m.author)}</b>${jobTitle(m.author, m.sender?.role) ? `<span>${esc(jobTitle(m.author, m.sender.role))}</span>` : ''}</div>`
      : ''
    return `<article class="talk-message ${mine ? 'mine' : ''}">
      <div class="talk-bubble">${who}<p>${prose(m.body)}</p>
      <footer><time>${formatTime(m.at)}</time>${status}
      ${!mine && drive().auto() ? btn('talk-follow', '交给 PM 跟进', 'text', m.id) : ''}
      </footer></div></article>
      ${
        pending
          ? `<article class="talk-message" id="liveReply" data-question="${esc(m.id)}">
      <div class="talk-bubble"><div class="reply-by">${avatar(m.recipient)}<b>${role(m.recipient)}</b>
      <i class="live"></i><span data-live-stage role="status">已发送，正在连接</span>${drive().duration(m.at)}
      ${btn('drive-stop-chat', '停止回复', 'text', m.id, 'stop')}</div>
      <p aria-live="off" hidden></p></div></article>`
          : ''
      }`
  }

  function employeeWork(t, id) {
    const tasks = actorTasks(t, id)
    const pending = tasks.filter((x) => !x.done)
    const focus =
      pending.find((x) => x.attempts?.at(-1)?.state === 'working') ||
      pending.find((x) => !x.after?.some((n) => !t.tasks[n - 1]?.done)) ||
      pending[0] ||
      tasks.at(-1)
    const active = t.job && Object.values(t.progress?.active || {}).find((a) => a.role === id)
    const review = t.reviews[id]
    if (t.status === 'paused') {
      return { label: '已暂停', text: t.pauseReason }
    }
    if (active) {
      return { label: '进行中', text: focus?.title || '' }
    }
    if (t.status === 'review' && t.reviewers.includes(id) && !review) {
      return { label: '待评审', text: '等待核对本轮方案和验收条件。' }
    }
    if (!focus) {
      const inspection = t.messages.findLast(
        (m) => m.version === t.version && m.author === id && m.kind === 'architecture'
      )
      return {
        label: inspection ? '已复核' : review ? labels[review.verdict] : '协作中',
        text: inspection?.body || review?.reason || ''
      }
    }
    const last = focus.attempts?.at(-1)
    const waiting = focus.after?.map((n) => t.tasks[n - 1]).filter((x) => x && !x.done) || []
    const owners = [...new Set(waiting.map((x) => x.owner))]
    const detail = waiting.length
      ? `等待 ${owners.join('、')} 交付后开始`
      : focus.done
        ? last?.file?.summary || focus.evidence
        : last?.detail || last?.file?.summary
    return {
      label: drive().taskState(t, focus),
      text: [focus.title, detail?.slice(0, 420)].filter(Boolean).join('\n')
    }
  }
  function handover(t) {
    if (t.status !== 'decided' || !t.tasks.length || !t.tasks.every((x) => x.done)) {
      return ''
    }
    const rows = t.tasks.map((x) => {
      const last = x.attempts?.at(-1)
      if (last?.state !== 'accepted' || !last.file) {
        return ''
      }
      const title = last.file.summary.trim()
      if (last.file.preview) {
        return `<p><b>${role(x.owner)}</b></p><div class="delivery-preview">${prose(last.file.preview)}</div>`
      }
      const short = title.length > 130 ? `${title.slice(0, 130)}…` : title
      return `<p><b>${role(x.owner)}</b>${esc(short)}</p>`
    })
    if (rows.some((row) => !row)) {
      return ''
    }
    const checked = t.tasks.flatMap((x) => x.attempts.at(-1).git?.checks || [])
    const owners = new Set(
      t.tasks.flatMap((x) => x.attempts.at(-1).git?.commits.map((c) => c.key) || [])
    )
    const tests = checked.filter((c) => c.testRun && c.exit === 0 && !c.empty && !c.invalid)
    const joint = tests.filter((c) => new Set([c.repo, ...Object.keys(c.withRepos || {})]).size > 1)
    const results = [
      owners.size ? `${owners.size} 个仓库有本轮提交` : '',
      tests.length
        ? `${tests.length} 条复测命令${joint.length ? `，含 ${joint.length} 条联测` : ''}`
        : '',
      checked.length > tests.length ? `${checked.length - tests.length} 条其他检查` : ''
    ].filter(Boolean)
    return `<div class="talk-delivery">${rows.join('')}${results.length ? `<small>${esc(results.join(' · '))}</small>` : ''}</div>`
  }
  function taskItem(t, id) {
    const p = t.progress || {}
    const mine = actorTasks(t, id)
    const notes = t.messages.filter(
      (m) => id === 'pm' || m.author === id || m.to === id || m.to === 'all'
    )
    const latest = notes.findLast((m) =>
      [
        'plan',
        'publish',
        'agree',
        'change',
        'blocked',
        'submitted',
        'return',
        'architecture',
        'check'
      ].includes(m.kind)
    )
    const individual = id !== 'pm' && employeeWork(t, id)
    const progress = t.job ? drive().waitDetails(t, id) : ''
    const handoff = !individual && !t.error && !t.job && handover(t)
    const recap = handoff ? drive().retrospective(t) : ''
    const text = individual
      ? individual.text
      : t.error ||
        p.question ||
        (t.job ? (progress ? '' : t.job.stage) : p.summary || latest?.body || t.summary)
    const badge = individual
      ? tag(individual.label === '已交付' ? 'agree' : 'sample', individual.label)
      : drive().badge(t)
    const details = expanded.has(summaryKey(t))
    const scope = drive().executionScope(t)
    const title = id === 'pm' ? '团队任务' : id === 'arch' ? '技术评审' : '我的任务'
    const docs = mine.filter((x) => x.attempts?.at(-1)?.file)
    const answered = !t.job && p.question && id === 'pm' && drive().auto()
    return `<article class="talk-work">
        <div class="spread"><div class="work-title">${icon('tasks')}<b>${esc(t.title)}</b></div>${badge}</div>
        <div class="work-meta">${title} · ${t.id}${mine.length ? ` · 已交付 ${mine.filter((x) => x.done).length}/${mine.length}` : ''}
          ${!individual && !recap && p.limit ? ` · ${drive().usage(p)}` : ''}
          ${!individual && t.job && p.started ? ` · ${drive().duration(p.started)}` : ''}</div>
        ${scope ? `<div class="work-meta">${esc(scope)}</div>` : ''}
        ${t.continueFrom ? `<div class="work-meta">沿用 ${esc(t.continueFrom.id)} · v${t.continueFrom.version} ${(t.basis || []).map((r) => `<code title="${esc(r.branch)}">${esc(r.key)} ${esc(r.commit.slice(0, 8))}</code>`).join(' ')}</div>` : ''}
        ${handoff || (text ? `<p class="work-text">${prose(text)}</p>` : '')}
        ${recap}
        ${progress}
        ${answered ? `<small>${p.questionKind === 'permission' ? '权限确认' : '产品选择'} · 选择下方建议后可编辑，发送后继续推进</small><div class="ask-options">${p.options?.map((s, i) => btn('talk-option', esc(s), 'outline', `${t.id}/${i}`)).join('') || ''}</div>` : ''}
        ${
          details
            ? `<div class="work-detail"><p>${esc(t.goal)}</p>${mine.map((x) => `<div class="work-check">${icon(x.done ? 'done' : 'todo')}<div><b>${role(x.owner)} · ${esc(drive().taskState(t, x))}</b><p>${esc(x.title)}</p>${x.requirements ? `<p class="muted">${esc(x.requirements)}</p>` : ''}${drive().results(t, x)}</div></div>`).join('')}
            ${notes
              .filter((m) =>
                ['architecture', 'change', 'return', 'repair', 'blocked'].includes(m.kind)
              )
              .slice(-3)
              .map((m) => `<p><b>${role(m.author)}</b> · ${esc(m.body)}</p>`)
              .join('')}</div>`
            : ''
        }
        <div class="work-foot">
        ${btn('talk-expand', details ? '收起' : docs.length ? '查看交付与验证' : '展开任务', 'text', t.id)}
        ${btn('topic', '全部记录', 'text', t.id)}
        ${!individual ? iterationButton(t) : ''}
        ${individual ? '' : t.job ? btn('talk-halt', t.job.queued ? '取消排队' : '停止执行', 'text stop-link', t.id, 'stop') : answered ? btn('talk-answer', '回答 PM', 'text', t.id, 'room') : drive().action(t)}
        </div>
      </article>`
  }

  function transcript(id, rows) {
    const feed = rows.map((m) => ({ at: m.at, body: item(m) }))
    for (const t of db.topics
      .filter(
        (t) =>
          !t.sample &&
          (t.progress || t.error) &&
          (id === 'pm' || t.reviewers.includes(id) || actorTasks(t, id).length)
      )
      .slice(0, 10)) {
      const at = t.messages[0]?.at || t.updated
      if (id === 'pm' && t.messages[0]?.author === 'human') {
        const long = t.goal.length > 190 && !expanded.has(summaryKey(t))
        feed.push({
          at,
          body: `<article class="talk-message mine"><div class="talk-bubble"><p>${esc(long ? `${t.goal.slice(0, 190)}…` : t.goal)}</p>
          <footer>${formatTime(at)} · 已交给 PM${long ? btn('talk-expand', '全文', 'text', t.id) : ''}</footer></div></article>`
        })
      }
      feed.push({ at, body: taskItem(t, id) })
    }
    return feed
      .sort((a, b) => a.at.localeCompare(b.at))
      .map((x) => x.body)
      .join('')
  }

  function teamPanel(id) {
    const entries = db.project.members
      .map((m) => {
        const activity = drive().activity(m.id)
        const status = activity.toLowerCase().startsWith(`${m.id} `)
          ? activity.slice(m.id.length).replace(/^[ ·]+/, '')
          : activity
        const pending =
          !activity &&
          m.id !== 'pm' &&
          db.topics.find((t) => t.job && actorTasks(t, m.id).some((x) => !x.done))
        return `<button type="button" class="talk-seat ${m.id === id ? 'chosen' : ''}" data-a="talk-open" data-id="${esc(m.id)}"
        aria-pressed="${m.id === id}" title="${esc(m.agentId)} · ${esc(m.scope)}">
        ${avatar(m.id)}<span><b>${role(m.id)}</b><small>${esc(status || (pending && employeeWork(pending, m.id).label) || jobTitle(m.id, m.role))}</small></span>${status ? '<i class="live"></i>' : ''}</button>`
      })
      .join('')
    const messages = db.mail.items.filter((m) => ![m.author, m.recipient].includes('human'))
    for (const t of db.topics.filter((t) => !t.sample)) {
      for (const m of t.messages.slice(-24)) {
        if (
          m.author === 'human' ||
          m.to === 'human' ||
          ![
            'message',
            'consult',
            'reply',
            'architecture',
            'assigned',
            'agree',
            'return',
            'repair',
            'change',
            'plan',
            'blocked',
            'commit'
          ].includes(m.kind)
        ) {
          continue
        }
        messages.push({ ...m, recipient: m.to, topic: t.id })
      }
    }
    const recent = messages
      .sort((a, b) => b.at.localeCompare(a.at))
      .slice(0, 12)
      .map((m) => {
        const author = m.sender?.agentId || m.author
        return `<div class="talk-event"><div><b title="${esc(author)}">${role(m.author)} → ${m.recipient === 'all' ? '团队' : role(m.recipient)}</b><time>${esc(m.at.slice(11, 16))}</time></div>
         <button type="button" data-a="${m.topic ? 'topic' : 'view'}" data-id="${esc(m.topic || 'inbox')}">${esc(m.body)}</button></div>`
      })
      .join('')
    return `<section class="talk-team ${panel ? 'visible' : ''}" aria-label="本项目的团队">
      <div class="spread"><h3>团队成员 <small>${db.project.members.length}</small></h3>${btn('talk-panel', '<span class="sr">收起团队</span>', 'quiet compact-toggle', '', 'close')}</div>
      <div class="talk-seats">${entries}</div>
      <div class="spread"><h3>协作动态</h3>${btn('view', '团队消息', 'text', 'inbox')}</div>
      ${recent || '<p class="muted">成员之间的消息和工作进展会出现在这里。</p>'}
    </section>`
  }
  const eligible = (t) =>
    !t.sample &&
    !t.job &&
    t.status === 'decided' &&
    t.decisions?.at(-1)?.version === t.version &&
    t.tasks.length &&
    t.tasks.every((x) => x.done) &&
    (t.basis?.length ||
      t.tasks.some(
        (x) =>
          x.attempts?.at(-1)?.state === 'accepted' && x.attempts.some((a) => a.git?.commits?.length)
      ))
  const iterate = (t) => `iterate/${t.id}/${t.version}`
  const canIterate = (t) => drive().auto() && window.OneiroiGit.enabled() && eligible(t)
  const iterationButton = (t) =>
    canIterate(t)
      ? btn('talk-iterate', '继续迭代', view === 'talk' ? 'text' : 'outline', iterate(t), 'play')
      : ''

  function options() {
    const list = []
    if (awake()) {
      list.push(['ask', '对话'])
    }
    if (peer() === 'pm' && drive().auto()) {
      for (const t of db.topics.filter(
        (t) => t.progress?.question && !t.job && t.status !== 'paused'
      )) {
        list.push([`reply/${t.id}`, `回复 ${t.id}`])
      }
      list.push(['run', '交给 PM 执行'])
      for (const t of db.topics.filter(canIterate)) {
        list.push([iterate(t), `迭代 ${t.id}`])
      }
    }
    list.push(['post', '仅留言'])
    return list
  }
  function method() {
    const allowed = options()
    const requested = modes.get(key())
    if (requested?.startsWith('iterate/') && !allowed.some(([v]) => v === requested)) {
      return 'stale'
    }
    return allowed.find(([v]) => v === requested)?.[0] || allowed[0][0]
  }
  function switchMode(value) {
    modes.set(key(), value)
    render()
    $('#talkText').focus({ preventScroll: true })
  }
  function page() {
    const id = peer()
    const member = db.project.members.find((x) => x.id === id)
    const profile = window.OneiroiChoices.label(db.project.profiles[id])
    const rows = entries()
    const older = history.get(key())?.before ?? thread()?.before
    const working = rows.some((m) => m.state === 'waiting')
    const busy = sending.has(key())
    const suggestions = prompts(id)
      .map((s, i) => btn('talk-prompt', s, 'outline', i))
      .join('')
    const mode = method()
    const reply = mode.startsWith('reply/')
    const followUp = mode.startsWith('iterate/')
    const target = reply || followUp ? db.topics.find((t) => t.id === mode.split('/')[1]) : null
    const execute = mode === 'run' || reply || followUp
    const disabled = busy || mode === 'stale' || (working && mode === 'ask')
    const choices = db.project.members
      .map(
        (m) =>
          `<option value="${esc(m.id)}" ${m.id === id ? 'selected' : ''}>${m.id === 'pm' ? 'PM · 技术负责人' : `${role(m.id)} · ${esc(m.role)}`}</option>`
      )
      .join('')
    const hint = followUp
      ? '新分支 · 最多 24 次调用'
      : mode === 'stale'
        ? '请重新选择起点'
        : mode === 'run'
          ? `新任务 · ${window.OneiroiGit.enabled() ? '本地分支' : '材料交付'} · 最多 24 次调用`
          : reply
            ? '回答后继续执行'
            : mode === 'ask'
              ? working
                ? '正在回复'
                : '只问答'
              : '不调用模型'
    const placeholder = followUp
      ? '在这次交付上继续做什么？'
      : mode === 'run'
        ? '描述要完成的任务、约束和验收条件…'
        : reply
          ? '写下你的选择或补充…'
          : mode === 'ask'
            ? `给 ${id === 'pm' ? 'PM' : esc(id)} 发消息…`
            : '给成员留言…'
    const sendLabel = followUp
      ? '开始迭代'
      : mode === 'run'
        ? '执行'
        : reply
          ? '继续'
          : mode === 'ask'
            ? '发送'
            : '留言'
    return `<div class="talk-layout"><section class="talk-page">
      <div class="spread talk-heading"><div class="row">${avatar(id)}<div class="talk-person">
      <select aria-label="选择对话成员" id="talkPeer">${choices}</select>
      <small title="${esc(member.agentId)}">${profile}</small></div></div>
      <div class="row">${btn('talk-memory', '身份与记忆', 'quiet', id, 'book')}${btn('talk-panel', '团队', 'quiet compact-toggle', '', 'team')}</div></div>
      <div id="conversation" data-thread="${esc(key())}" role="log" aria-label="对话记录" tabindex="0">
       ${older ? btn('talk-older', '查看更早的消息', 'text', older) : ''}
       ${
         transcript(id, rows) ||
         `<div class="talk-empty">${avatar(id)}<h1>${id === 'pm' ? '今天想让团队做什么？' : `和 ${role(id)} 对话`}</h1>
       <p>${id === 'pm' ? '和 PM 讨论想法、确认进展，也可以直接交给团队执行。' : esc(member.scope)}</p>
       <div class="talk-prompts">${awake() ? suggestions : btn('choices-admin', '开启自动回复', 'outline', '', 'tuning')}</div></div>`
       }
      </div>
      <div data-drive-service hidden></div>
      <form id="talkForm" class="talk-input ${execute ? 'executing' : ''}">
        ${
          followUp
            ? `<div class="reply-context"><b>从 ${esc(target.id)} · v${target.version} 继续</b> · ${esc(target.title)}<br>使用已验收的本地提交，不自动合并到主分支。</div>`
            : mode === 'stale'
              ? '<div class="reply-context">上次选定的交付已变化，草稿已保留。请重新选择发送方式。</div>'
              : target
                ? `<div class="reply-context">${esc(target.progress.question)}</div>`
                : ''
        }
        <textarea id="talkText" aria-label="对话内容" maxlength="${reply ? 1600 : execute ? 6000 : 3000}" rows="2" placeholder="${placeholder}">${esc(drafts.get(key()))}</textarea>
        <div class="spread"><div class="talk-controls">
        <select aria-label="发送方式" id="talkMode" ${busy ? 'disabled' : ''}>${mode === 'stale' ? '<option selected disabled>重新选择</option>' : ''}${options()
          .map(
            ([value, label]) =>
              `<option value="${esc(value)}" ${value === mode ? 'selected' : ''}>${esc(label)}</option>`
          )
          .join('')}</select>
        ${mode === 'ask' && id === 'pm' && drive().auto() ? btn('talk-execute', '交给 PM 执行', 'text', '', 'play', busy) : ''}
        ${!awake() ? btn('choices-admin', '模型与权限', 'text', '', 'tuning') : ''}</div>
        <div class="row"><small>${hint}</small><button type="submit" name="${esc(mode)}" class="primary talk-send" ${disabled ? 'disabled' : ''}>${icon(execute ? 'play' : 'arrow')}${busy ? '发送中' : sendLabel}</button></div></div>
      </form>
      <small class="talk-help">Enter 发送 · Shift + Enter 换行 · ${execute ? '只在授权范围执行，可随时停止' : '仅在本项目保存'}</small>
    </section>${teamPanel(id)}</div>`
  }
  function position() {
    const log = $('#conversation')
    const text = $('#talkText')
    if (!log || !text || log.dataset.thread !== key()) {
      return null
    }
    return {
      thread: key(),
      sideTop: $('.talk-team')?.scrollTop,
      top: log.scrollTop,
      end: log.scrollHeight - log.scrollTop - log.clientHeight < 42,
      focus: document.activeElement === text,
      start: text.selectionStart,
      stop: text.selectionEnd,
      scroll: text.scrollTop
    }
  }
  function restore(prior) {
    const log = $('#conversation')
    if (!log) {
      return
    }
    const same = prior?.thread === key()
    log.scrollTop = !same || forceEnd || prior.end ? log.scrollHeight : prior.top
    forceEnd = false
    if (same) {
      $('.talk-team').scrollTop = prior.sideTop || 0
    }
    listen()
    if (same && prior.focus) {
      const text = $('#talkText')
      text.focus({ preventScroll: true })
      text.setSelectionRange(prior.start, prior.stop)
      text.scrollTop = prior.scroll
    }
  }
  function fill(s) {
    const text = $('#talkText')
    if (text.value && text.value !== s) {
      return toast('已有草稿，发送或清空后再选择')
    }
    text.value = s
    drafts.set(key(), s)
    text.focus()
  }
  async function open(id, initial = '') {
    if (!Object.hasOwn(db.roles, id)) {
      return
    }
    if ($('#dialog').open) {
      $('#dialog').close()
    }
    window.OneiroiStaff.leaveIntake()
    panel = false
    selected.set(projectId, id)
    localStorage.setItem(`oneiroi.peer.${projectId}`, id)
    view = 'talk'
    $('#sidebar').classList.remove('shown')
    render()
    window.scrollTo(0, 0)
    if (initial) {
      switchMode(awake() ? 'ask' : 'post')
      fill(initial.slice(0, 3000))
    }
    await refresh(true)
  }
  async function handle(action, id) {
    if (action === 'talk-open') {
      return open(id)
    }
    if (action === 'talk-room') {
      const dest = $('#target').value
      const text = $('#body').value.trim()
      if (text.length > 2700) {
        return toast('请将提问缩短到 2700 字以内')
      }
      const t = current()
      return open(
        dest === 'all' ? 'pm' : dest,
        `关于 ${t.id} · v${t.version}「${t.title}」\n${text}`
      )
    }
    if (action === 'talk-panel') {
      panel = !panel
      render()
      return
    }
    if (action === 'talk-expand') {
      const target = db.topics.find((t) => t.id === id)
      if (!target) {
        return
      }
      const name = summaryKey(target)
      if (expanded.has(name)) {
        expanded.delete(name)
      } else {
        expanded.add(name)
      }
      render()
      return
    }
    if (action === 'talk-halt') {
      const t = db.topics.find((t) => t.id === id)
      if (!t?.job) {
        return refresh(true)
      }
      await api({ action: 'meeting_stop', actor: 'human', id, key: t.job.key })
      return refresh(true)
    }
    if (action === 'talk-answer' || action === 'talk-option') {
      const [topic, n] = id.split('/')
      const t = db.topics.find((x) => x.id === topic)
      if (!t?.progress?.question) {
        return refresh(true)
      }
      switchMode(`reply/${topic}`)
      if (n !== undefined) {
        fill(t.progress.options[Number(n)])
      }
      return
    }
    if (action === 'talk-prompt') {
      switchMode('ask')
      return fill(prompts(peer())[Number(id)])
    }
    if (action === 'talk-memory') {
      return memory(id)
    }
    if (action === 'talk-retry') {
      switchMode('ask')
      return fill(entries().find((m) => m.id === id).body)
    }
    if (action === 'talk-iterate') {
      const pid = projectId
      if (view !== 'talk' || peer() !== 'pm') {
        await open('pm')
      }
      if (pid !== projectId || view !== 'talk' || peer() !== 'pm') {
        return
      }
      if (!db.topics.some((t) => iterate(t) === id && canIterate(t))) {
        return toast('交付已变化，请重新选择')
      }
      return switchMode(id)
    }
    if (action === 'talk-execute') {
      return switchMode('run')
    }
    if (action === 'talk-follow') {
      const answer = entries().find((m) => m.id === id)
      const parent = entries().find((m) => m.id === answer.parent)
      const summary = `${parent?.body || '请根据以下反馈安排后续工作。'}\n\n${answer.author} 的建议，交付前需核实\n${answer.body}`
      const pid = projectId
      if (drafts.get(`${projectId}/pm`)) {
        return toast('请先处理 PM 会话中的草稿')
      }
      await open('pm')
      if (pid !== projectId || view !== 'talk' || peer() !== 'pm') {
        return
      }
      switchMode('run')
      return fill(summary.slice(0, 6000))
    }
    if (action === 'talk-older') {
      const k = key()
      const older = await api({
        action: 'inbox_read',
        actor: 'human',
        peer: peer(),
        before: Number(id)
      })
      if (k !== key() || view !== 'talk') {
        return
      }
      const log = $('#conversation')
      const offset = log.scrollHeight - log.scrollTop
      history.set(k, { items: [...entries(), ...older.items], before: older.before })
      render()
      $('#conversation').scrollTop = $('#conversation').scrollHeight - offset
    }
  }

  async function send(e) {
    const to = peer(),
      k = key()
    const text = $('#talkText')
    const body = text.value.trim()
    if (!body) {
      return text.focus()
    }
    if (sending.has(k)) {
      return
    }
    sending.add(k)
    const mode = method()
    if (mode === 'stale' || mode !== e.submitter?.name || body.length > text.maxLength) {
      sending.delete(k)
      return toast(`请确认发送方式，内容最多 ${text.maxLength} 字`)
    }
    const snapshot = text.value
    for (const button of e.target.querySelectorAll('button')) {
      button.disabled = true
    }
    try {
      const common = { actor: 'human', teamVersion: db.project.teamVersion }
      if (mode === 'run' || mode.startsWith('iterate/')) {
        const [, id, version] = mode.split('/')
        const continueFrom = id ? { id, version: Number(version) } : undefined
        const result = await api({ ...common, action: 'idea', goal: body, continueFrom })
        if (k === key()) {
          active = result.id
        }
      } else if (mode.startsWith('reply/')) {
        const topic = db.topics.find((t) => t.id === mode.split('/')[1])
        await api({
          ...common,
          action: 'drive',
          id: topic.id,
          version: topic.version,
          answer: body
        })
      } else {
        await api({ ...common, action: 'inbox_send', to, body, ask: mode === 'ask' })
      }
      modes.delete(k)
      if (drafts.get(k) === snapshot) {
        drafts.delete(k)
      }
      if (view === 'talk' && k === key()) {
        if ($('#talkText').value === snapshot) {
          $('#talkText').value = ''
        }
        forceEnd = true
      }
    } catch (error) {
      if (k === key()) {
        toast(error.message)
      }
    } finally {
      sending.delete(k)
      if (view === 'talk' && k === key()) {
        render()
        await refresh(true)
      }
    }
  }
  function memory(id) {
    const m = db.project.members.find((x) => x.id === id)
    const note = db.project.memberBriefings?.[id]
    const version = note?.version || 0
    const token = projectId
    const teamVersion = db.project.teamVersion
    const tasks = db.topics.flatMap((t) =>
      t.tasks.filter((x) => x.owner === id || id === 'pm').map((x) => ({ t, x }))
    )
    const activeTasks = tasks.filter(({ x }) => !x.done)
    const delivered = tasks.filter(({ x }) => x.done).slice(0, 4)
    const links = [...activeTasks, ...delivered]
      .slice(0, 10)
      .map(({ t, x }) =>
        btn(
          'desk-task',
          `${esc(x.owner)} · ${esc(x.title)} <small>${esc(window.OneiroiDrive.taskState(t, x))}</small>`,
          'memo-task',
          `${t.id}/${x.id}`
        )
      )
      .join('')
    const decisions = db.topics
      .filter((t) => t.status === 'decided')
      .slice(0, 6)
      .map((t) =>
        btn(
          'topic',
          `${esc(t.title)} · v${t.version}<small>${esc(t.decisions.at(-1).conclusion.slice(0, 180))}</small>`,
          'memo-task',
          t.id
        )
      )
      .join('')
    const recent = db.mail.items
      .filter((x) => [x.author, x.recipient].includes(id) || x.recipient === 'all')
      .slice(0, 6)
    if ($('#dialog').open) {
      $('#dialog').close()
    }
    modal(
      `${role(id)} · 上下文与记忆`,
      `<div class="tags">${tag('sample', m.agentId)} ${esc(m.role)}</div>
      <p>${esc(m.scope)}</p>
      <label for="briefingText">固定给 ${role(id)} 的记忆</label>
      <textarea name="body" id="briefingText" maxlength="2400" rows="4" placeholder="长期约定、交接信息、常见误区…">${esc(note?.body)}</textarea>
      <small>保存在本项目，后续调用该成员时会发给所选模型。清空保存即可移除。请勿填写密钥。</small>
      <details class="memo-section" open><summary>当前任务与近期交付</summary>${links || '<p>还没有任务。</p>'}</details>
      <details class="memo-section"><summary>项目目标与生效决策</summary><p>${esc(db.project.brief)}</p>${decisions}</details>
      <details class="memo-section"><summary>近期收到和发出的消息</summary>${recent.map((x) => `<p>${role(x.author)} → ${x.recipient === 'all' ? '全体' : role(x.recipient)} · ${esc(x.body.slice(0, 300))}</p>`).join('') || '<p>暂无消息。</p>'}</details>
      <details class="memo-section"><summary>本机笔记 · context.md</summary><small>仅供你在本机查看，默认不会随模型请求发送。</small><pre id="localContext">正在读取…</pre></details>
      <small>这里展示可用资料。每次任务会按需选取，模型的临时会话不会完整保留。</small>`,
      '保存记忆',
      async ({ body }) => {
        if (projectId !== token) {
          throw new Error('项目已切换')
        }
        await api({
          action: 'member_briefing',
          actor: 'human',
          member: id,
          body,
          teamVersion,
          version
        })
        toast(body.trim() ? '已保存给该成员的记忆' : '已清空该成员的固定记忆')
      }
    )
    const local = $('#localContext')
    api({ action: 'member_context', actor: 'human', member: id })
      .then((data) => {
        local.textContent = data.text + (data.truncated ? '\n… 仅展示前 16 KB' : '')
      })
      .catch((err) => {
        local.textContent = err.message
      })
  }

  document.addEventListener('submit', (e) => {
    if (e.target.id !== 'talkForm') {
      return
    }
    e.preventDefault()
    send(e).catch((err) => toast(err.message))
  })
  document.addEventListener('change', (e) => {
    if (e.target.id === 'talkMode') {
      switchMode(e.target.value)
      return
    }
    if (e.target.id === 'talkPeer') {
      open(e.target.value).catch((err) => toast(err.message))
    }
  })
  document.addEventListener('input', (e) => {
    if (e.target.id === 'talkText') {
      drafts.set(key(), e.target.value)
    }
  })
  document.addEventListener('compositionstart', (e) => {
    if (e.target.id === 'talkText') {
      composing = true
    }
  })
  document.addEventListener('compositionend', () => {
    composing = false
  })
  document.addEventListener('keydown', (e) => {
    if (
      e.target.id !== 'talkText' ||
      e.isComposing ||
      composing ||
      e.keyCode === 229 ||
      e.shiftKey ||
      e.altKey ||
      e.repeat ||
      e.key !== 'Enter'
    ) {
      return
    }
    e.preventDefault()
    const button = $('#talkForm button[type=submit]')
    if (button && !button.disabled) {
      $('#talkForm').requestSubmit(button)
    }
  })
  return {
    open,
    iterationButton,
    peer,
    handle,
    page,
    position,
    unsubscribe,
    restore,
    editing: () => view === 'talk' && composing
  }
})()
