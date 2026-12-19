'use strict'

paths.talk = paths.room
pages.talk = '直接对话'

window.OneiroiTalk = (() => {
  const selected = new Map()
  const drafts = new Map()
  const history = new Map()
  const sending = new Set()
  const peer = () => {
    const prior = selected.get(projectId)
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

  function item(m) {
    const question = m.author === 'human'
    const failed = ['failed', 'stopped'].includes(m.state)
    const pending = m.state === 'waiting'
    const status = pending
      ? `<i class="live"></i>答复中 · ${window.OneiroiDrive.duration(m.at)} ${btn('drive-stop-chat', '停止答复', 'text', m.id)}`
      : failed
        ? `${esc(m.error || '未收到答复')} ${btn('talk-retry', '重新编辑', 'text', m.id)}`
        : question
          ? m.kind === 'question'
            ? '已答复'
            : '已留言'
          : esc(m.profile)
    return `<article class="talk-message ${question ? 'mine' : ''}">
      <div class="talk-bubble"><p>${esc(m.body)}</p>
      <footer><time>${esc(m.at.slice(5, 16).replace('T', ' '))}</time>${status}
      ${!question && window.OneiroiDrive.auto() ? btn('talk-follow', '交给 PM 跟进', 'text', m.id) : ''}
      </footer></div></article>`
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
    const model = awake() ? profile : '自动答复未开启'
    const choices = db.project.members
      .map(
        (m) =>
          `<option value="${esc(m.id)}" ${m.id === id ? 'selected' : ''}>${role(m.id)} · ${esc(m.role)}</option>`
      )
      .join('')
    return `<section class="talk-page">
      <div class="spread talk-heading"><div class="row">${avatar(id)}<div class="talk-person">
      <select aria-label="选择对话成员" id="talkPeer">${choices}</select>
      <small>${model}</small></div></div>
      ${btn('talk-memory', '上下文与记忆', 'outline', id, 'book')}</div>
      <div id="conversation" data-thread="${esc(key())}" role="log" aria-label="对话记录" tabindex="0">
       ${older ? btn('talk-older', '查看更早的消息', 'text', older) : ''}
       ${
         rows.map(item).join('') ||
         `<div class="talk-empty"><h1>和 ${role(id)} 对话</h1>
       <p>${id === 'pm' ? '可以直接问团队进度、阻塞和验证结果。需要执行时再交给 PM。' : esc(member.scope)}</p>
       <div class="talk-prompts">${suggestions}</div></div>`
       }
      </div>
      <div data-drive-service hidden></div>
      <form id="talkForm" class="talk-input">
        <textarea id="talkText" aria-label="对话内容" maxlength="3000" rows="3" placeholder="${awake() ? `向 ${id === 'pm' ? 'PM' : esc(id)} 提问，或仅留言…` : '给成员留言…'}">${esc(drafts.get(key()))}</textarea>
        <div class="spread"><small>${awake() ? (working ? '正在等待上一条回复' : '提问会调用一次模型') : '留言不调用模型'}</small>
        <div class="row">${window.OneiroiDrive.auto() ? btn('talk-execute', '交给 PM 执行', 'text', '', 'play', busy) : ''}
        <button type="submit" name="post" class="${awake() ? 'outline' : 'primary'}" ${busy ? 'disabled' : ''}>仅留言</button>
        ${awake() ? `<button type="submit" name="ask" class="primary" ${working || busy ? 'disabled' : ''}>${icon('send')}提问</button>` : ''}</div></div>
      </form>
      <small class="talk-help">仅本团队可见 · 对话保存在团队消息中${awake() ? ' · ⌘ / Ctrl + Enter 提问' : ''}</small>
    </section>`
  }
  function position() {
    const log = $('#conversation')
    const text = $('#talkText')
    if (!log || !text || log.dataset.thread !== key()) {
      return null
    }
    return {
      thread: key(),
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
    selected.set(projectId, id)
    view = 'talk'
    $('#sidebar').classList.remove('shown')
    render()
    window.scrollTo(0, 0)
    if (initial) {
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
    if (action === 'talk-prompt') {
      return fill(prompts(peer())[Number(id)])
    }
    if (action === 'talk-memory') {
      return memory(id)
    }
    if (action === 'talk-retry') {
      return fill(entries().find((m) => m.id === id).body)
    }
    if (action === 'talk-execute') {
      return window.OneiroiDrive.idea($('#talkText').value.trim())
    }
    if (action === 'talk-follow') {
      const answer = entries().find((m) => m.id === id)
      const parent = entries().find((m) => m.id === answer.parent)
      const summary = `${parent?.body || '请根据以下反馈安排后续工作。'}\n\n${answer.author} 的建议，交付前需核实\n${answer.body}`
      return window.OneiroiDrive.idea(summary.slice(0, 6000))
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
    const ask = e.submitter?.name === 'ask'
    const snapshot = text.value
    for (const button of e.target.querySelectorAll('button')) {
      button.disabled = true
    }
    try {
      await api({
        action: 'inbox_send',
        actor: 'human',
        to,
        body,
        ask,
        teamVersion: db.project.teamVersion
      })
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
      !(e.metaKey || e.ctrlKey) ||
      e.key !== 'Enter'
    ) {
      return
    }
    e.preventDefault()
    const button = $('#talkForm button[name=ask]')
    if (button && !button.disabled) {
      $('#talkForm').requestSubmit(button)
    }
  })
  return {
    open,
    peer,
    handle,
    page,
    position,
    restore,
    editing: () => view === 'talk' && composing
  }
})()
