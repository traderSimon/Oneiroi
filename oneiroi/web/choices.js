'use strict'
Object.assign(paths, {
  tuning:
    'M4 8h4m4 0h8M4 16h9m4 0h3M12 8a2 2 0 1 1-4 0 2 2 0 0 1 4 0Zm5 8a2 2 0 1 1-4 0 2 2 0 0 1 4 0Z',
  infinity: 'M12 12C9 8 8 7 6 7a5 5 0 0 0 0 10c2 0 3-1 6-5s4-5 6-5a5 5 0 0 1 0 10c-2 0-3-1-6-5Z',
  pin: 'M8 10V7a4 4 0 0 1 8 0v3M5 10h14v11H5zM12 14v3'
})
window.OneiroiChoices = (() => {
  const labels = {
    minimal: '极低',
    low: '低',
    medium: '中',
    high: '高',
    xhigh: '极高',
    max: 'Max',
    ultra: 'Ultra',
    persistent: '持续'
  }
  const catalog = () => db.catalog.models
  const lookup = (id) => catalog().find((item) => item.id === id)
  function fallback(pm = false) {
    const model = catalog()[0]
    return {
      model: model.id,
      effort: pm && model.efforts.includes('high') ? 'high' : model.default,
      managed: !pm
    }
  }
  function label(value) {
    if (!value) {
      return '使用默认设置'
    }
    const model = lookup(value.model)?.name || value.model || 'Codex 默认模型'
    return `${esc(model)} · ${esc(labels[value.effort] || value.effort)}`
  }
  const option = (v, s, current) =>
    `<option value="${esc(v)}" ${current === v ? 'selected' : ''}>${esc(s)}</option>`
  function controls(key, settings, scope = 'team', last) {
    const pm = key === 'pm'
    const v = settings || fallback(pm)
    const models = catalog()
    const optionsForMember =
      v.model === '' && !lookup('')
        ? [
            {
              id: '',
              name: 'Codex 默认模型',
              efforts: ['low', 'medium', 'high'],
              default: 'medium'
            },
            ...models
          ]
        : models
    const m = optionsForMember.find((x) => x.id === v.model)
    const current = m?.name || v.model || 'Codex 默认模型'
    const active = v.effort === 'persistent'
    const compatible = m?.efforts.includes('persistent')
    const user = pm ? 'PM' : key || '新成员'
    const base = last || (active ? m?.default : v.effort)
    const alternatives = (m?.efforts || []).filter((x) => x !== 'persistent')
    const options = alternatives
      .map((i) => option(i, labels[i] + (i === 'ultra' || i === 'max' ? '' : ` · ${i}`), v.effort))
      .join('')
    const missing = !m || !m.efforts.includes(v.effort)
    const persistentHint = compatible
      ? '持续完成本次任务，可手动停止。可能增加用量。'
      : '此型号暂不支持持续模式'
    return `<div class="run-choice" data-key="${esc(key)}" data-scope="${scope}" data-last="${esc(base)}">
      <div class="run-line">
      ${scope === 'draft' || scope === 'followup' ? '<span class="run-pm">PM 模型</span>' : ''}
      <label class="bare-select run-model"><span>${esc(current)}</span>${icon('down')}<select data-run="model" aria-label="${esc(user)} 模型">
      ${!m ? option(v.model, `${current} · 不可用`, v.model) : ''}
      ${optionsForMember.map((x) => option(x.id, x.name, v.model)).join('')}</select></label>
      <label class="bare-select run-effort"><span>${active ? 'Persistent' : `推理 · ${esc(labels[v.effort])}`}</span>${icon('down')}
      <select data-run="effort" aria-label="${esc(user)} 推理强度">${active ? option('persistent', '持续 · Persistent', 'persistent') : missing ? option(v.effort, '当前强度不可用', v.effort) : ''}${options}</select></label>
      <button type="button" class="persist-toggle" data-run="persistent" aria-label="${esc(user)} 持续模式" aria-pressed="${active}" ${compatible || active ? '' : 'disabled'} title="${persistentHint}">${icon('infinity')}${compatible || active ? '持续模式' : '不支持持续'}</button>
      ${pm ? '' : `<label class="toggle delegation" title="关闭后由你锁定此人的模型和强度"><input type="checkbox" data-run="managed" aria-label="${esc(user)} 由 PM 调配" ${v.managed ? 'checked' : ''}><i></i>由 PM 调配</label>`}
      ${scope === 'draft' ? btn('choices-rules', 'PM 权限', 'quiet permission-edit', '', 'tuning') : ''}
      </div>
      ${missing ? '<small class="run-invalid">当前组合已不可用，请重新选择。</small>' : active ? '<small class="run-extended">持续模式使用 Codex 的长时推理，可随时停止，可能消耗更多额度。</small>' : ''}
    </div>`
  }
  function read(row) {
    return {
      model: row.querySelector('[data-run="model"]').value,
      effort: row.querySelector('[data-run="effort"]').value,
      managed: !!row.querySelector('[data-run="managed"]')?.checked
    }
  }
  function change(input) {
    const row = input.closest('.run-choice')
    if (!row) {
      return
    }
    const { key, scope, last } = row.dataset
    const changed = input.dataset.run
    const v = read(row)
    const model = lookup(v.model)
    if (changed === 'model' && model && !model.efforts.includes(v.effort)) {
      const was = v.effort
      v.effort = key === 'pm' && model.efforts.includes('high') ? 'high' : model.default
      toast(`${model.name} 不支持${labels[was]}，已切换为${labels[v.effort]}`)
    }
    if (changed === 'persistent') {
      v.effort =
        v.effort === 'persistent'
          ? model?.efforts.includes(last)
            ? last
            : model?.default || 'medium'
          : 'persistent'
    }
    if (changed !== 'managed') {
      v.managed = false
    }
    if (scope === 'draft') {
      draft.pmProfile = v
    }
    const prior = v.effort === 'persistent' ? last : v.effort
    row.innerHTML = contents(controls(key, v, scope, prior))
    row.dataset.last = prior
    row.querySelector(`[data-run="${changed}"]`)?.focus({ preventScroll: true })
  }
  function contents(html) {
    const node = document.createElement('template')
    node.innerHTML = html
    return node.content.firstElementChild.innerHTML
  }
  document.addEventListener('change', (e) => {
    const el = e.target
    if (el.matches('select[data-run],input[data-run]')) {
      change(el)
    }
    if (el.id === 'permAuto') {
      $('#permSources').disabled = !el.checked
      $('#permBranches').disabled = !el.checked || $('#permBranches').dataset.empty === 'true'
      if (!el.checked) {
        $('#permSources').checked = false
        $('#permBranches').checked = false
      }
    }
    if (el.id === 'permTuning') {
      $('#permPersistent').disabled = !el.checked
      if (!el.checked) {
        $('#permPersistent').checked = false
      }
    }
    if (el.id === 'meetingEngine' || el.id === 'engine') {
      const banner = $('#meetingChoices')
      if (banner) {
        banner.hidden = el.value !== 'codex'
      }
    }
  })
  document.addEventListener('click', (e) => {
    const input = e.target.closest('button[data-run="persistent"]')
    if (input) {
      change(input)
    }
  })
  function rules(settings, repos = db.project.repositories) {
    const item = (id, title, explainer, enabled, disabled = false) => `<label class="rule-row">
    <span><b>${title}</b><small>${explainer}</small></span>
    <span class="toggle"><input type="checkbox" id="${id}" data-empty="${!repos.length}" aria-label="${title}" ${enabled ? 'checked' : ''} ${disabled ? 'disabled' : ''}><i></i></span></label>`
    return `<section class="rule-box">
      ${item('permAuto', 'PM 自主推进', '新想法和启动议题可自动开会、修订、发布内部决定并交付材料。相关成员可召集，每次最多 24 次模型调用。', settings.autopilot)}
      ${item('permTalk', '同事直接交流与自动答复', '不依赖会议。每个定向问题调用收件人一次。普通消息随时可发。', settings.talk)}
      ${item('permBranches', 'Git 分支开发', repos.length ? `范围为本团队的 ${repos.length} 个仓库。${window.OneiroiGit.notice}` : '先添加 Git 仓库，再开启分支开发。', settings.branches, !settings.autopilot || !repos.length)}
      ${item('permSources', '执行任务时只读检索代码', '关闭分支开发时，成员仍可按关键词检索并把匹配摘录发给 Codex。', settings.sources, !settings.autopilot)}
      ${item('permStaffing', '按议题增减员工', 'PM 可以补充岗位、调离空闲成员。未交付和待评审事项需要先交接。', settings.staffing)}
      ${item('permTuning', '为员工选择模型和推理强度', '组队和重新拆解议题时按任务分配。你锁定的配置始终保留。', settings.tuning)}
      ${item('permPersistent', '允许 PM 为员工开启持续模式', '只对受委托的员工生效，不影响 PM 自己。长时调用可能增加用量。', settings.persistent, !settings.tuning)}
      </section>`
  }
  function readRules() {
    return {
      autopilot: $('#permAuto').checked,
      talk: $('#permTalk').checked,
      sources: $('#permSources').checked,
      branches: $('#permBranches').checked,
      staffing: $('#permStaffing').checked,
      tuning: $('#permTuning').checked,
      persistent: $('#permPersistent').checked
    }
  }
  function source() {
    return `<div class="run-source"><small id="modelOrigin">${db.catalog.source === 'default' ? '没有本机型号列表，当前沿用 Codex 默认型号' : '型号及可用强度来自本机 Codex'}</small>${btn('choices-refresh', '刷新模型', 'text', '', 'retry')}</div>`
  }
  function settings(members) {
    return Object.fromEntries(
      Array.from(document.querySelectorAll('#dialog .run-choice')).map((row, i) => [
        members?.[i]?.id || row.dataset.key,
        read(row)
      ])
    )
  }
  function save(values, explicit) {
    return api({
      action: 'project_profiles',
      actor: 'human',
      teamVersion: db.project.teamVersion,
      repositories: db.project.repositories.map((r) => r.path),
      profiles: values,
      autonomy: explicit
    })
  }
  function heading(member) {
    const text = member.id === 'pm' ? 'PM' : member.id
    return `<div class="person-choice"> <div class="row">${avatar(member.id)}<b>${esc(text)}</b><small>${esc(member.role)}</small></div>
      ${controls(member.id, db.project.profiles[member.id])}</div>`
  }
  function admin() {
    const p = db.project
    modal(
      '模型与 PM 权限',
      `<div class="admin-profiles">
      ${heading(p.members.find((m) => m.id === 'pm'))}
      <small>PM 规划、调配、核验和纪要都沿用此设置。运行中改动团队配置将中止当前自主推进。</small>
      ${rules(p.autonomy)}
      <h3>员工 · ${p.members.length - 1}</h3>
      <small>手动修改会锁定该员工的设置。重新开启「由 PM 调配」即可交还权限。</small>
      ${p.members
        .filter((m) => m.id !== 'pm')
        .map(heading)
        .join('')}
      ${source()}
    </div>`,
      '保存设置',
      async () => {
        await save(settings(), readRules())
        toast('配置已保存，下次运行生效')
      }
    )
  }
  function meeting(hidden = false) {
    const p = db.project
    return `<div id="meetingChoices" ${hidden ? 'hidden' : ''}>
    <div class="meeting-profile">${icon('pm')}<b>PM</b> ${label(p.profiles.pm)}</div>
    <small>${p.autonomy.staffing || p.autonomy.tuning ? '重新拆解时，PM 可以在授权范围内调配团队。' : 'PM 调配权限已关闭。'}员工按个人配置评审。</small>
    <details><summary>查看员工配置</summary>
    ${p.members
      .filter((m) => m.id !== 'pm')
      .map(
        (m) =>
          `<small class="mini-run">${esc(m.id)} · ${label(p.profiles[m.id])}${p.profiles[m.id].managed ? '' : ' · 已锁定'}</small>`
      )
      .join('')}
    </details></div>`
  }
  function log(p) {
    if (!p.teamLog?.length) {
      return ''
    }
    return `<details class="team-changes"><summary>调配记录 · ${p.teamLog.length}</summary>
      ${p.teamLog
        .toReversed()
        .map(
          (ev) =>
            `<article><div class="row"><b>${ev.actor === 'pm' ? 'PM' : '负责人'}${ev.source ? ` · ${esc(ev.source)}` : ''}</b><small>${esc(ev.at.slice(0, 16).replace('T', ' '))}</small></div><p>${esc(ev.reason)}</p><small>${[
              ['加入', ev.added],
              ['调离', ev.removed],
              ['更新', ev.changed]
            ]
              .filter((x) => x[1].length)
              .map(([kind, ids]) => `${kind} ${esc(ids.join('、'))}`)
              .join(' · ')}</small>${Object.entries(ev.profiles || {})
              .map(
                ([id, profile]) =>
                  `<small class="trace-setting">${esc(id)} · ${label(profile)}</small>`
              )
              .join('')}</article>`
        )
        .join('')}
    </details>`
  }
  function actions(p) {
    return `<div class="team-control"><h2>项目团队</h2><div class="row">
    ${btn('choices-admin', '模型与权限', 'outline', '', 'tuning')}
    ${btn('editTeam', '调整人员', 'outline', '', 'edit')}
    ${db.modes.codex ? btn('choices-delegate', '交给 PM 调配', 'primary', '', 'pm') : ''}</div></div>
    ${log(p)}`
  }
  function delegate() {
    const p = db.project
    if (!p.autonomy.staffing && !p.autonomy.tuning) {
      return modal(
        '开启 PM 调配权限',
        `<p>此团队尚未委托 PM 调配，请选择允许的操作。保存后可向 PM 说明这次要解决的问题。</p>${rules(p.autonomy)}`,
        '保存权限',
        async () => save({}, readRules())
      )
    }
    const topics = db.topics.filter((t) => !t.job)
    if (!topics.length) {
      return modal(
        '交给 PM 调配',
        '<p>请先创建一项议题或等待正在进行的会议结束。新建议题时可直接选择 Codex，让 PM 按任务调配。</p>'
      )
    }
    modal(
      '交给 PM 调配',
      `<div class="meeting-profile">${icon('pm')}<b>PM</b> ${label(p.profiles.pm)}</div>
      <label>关联议题</label><select name="topic">${topics.map((t) => option(t.id, t.title, active)).join('')}</select>
      ${field('request', '这次要解决什么问题？', '', 4, '例如，新增离线同步，检查是否要补岗。让负责冲突处理的人提高推理强度。')}
      <p>PM 将结合议题、分工和未结事项，直接${[p.autonomy.staffing ? '增减人员' : '', p.autonomy.tuning ? '调整未锁定的模型和强度' : ''].filter(Boolean).join('、')}。你可以停止运行或在调配记录中核对结果。</p>
      <small>使用当前 Codex 额度。发送项目、关联议题与讨论、分工和组队时引用的摘录。</small>`,
      '让 PM 评估并执行',
      async ({ topic, request }) => {
        const t = topics.find((item) => item.id === topic)
        await api({
          action: 'meeting',
          job: 'team',
          actor: 'human',
          teamVersion: p.teamVersion,
          mode: 'codex',
          id: t.id,
          version: t.version,
          request
        })
        active = t.id
        view = 'room'
        tab = 'chat'
        window.scrollTo(0, 0)
      }
    )
  }
  async function handle(action, el) {
    if (action === 'choices-admin') {
      return admin()
    }
    if (action === 'choices-delegate') {
      return delegate()
    }
    if (action === 'choices-rules') {
      modal(
        'PM 权限',
        `<p>你决定 PM 可以自行处理哪些事。建队后也可以在「模型与权限」里更改。</p>${rules(draft.autonomy, draft.repos)}${source()}`,
        '保存权限',
        () => {
          draft.autonomy = readRules()
        }
      )
    }
    if (action === 'choices-refresh') {
      el.disabled = true
      const target = $('#modelOrigin')
      target.textContent = '正在读取本机 Codex 模型…'
      try {
        const data = await api({ action: 'models_refresh', actor: 'human' })
        db.catalog = data.catalog
        for (const row of document.querySelectorAll('.run-choice')) {
          const { key, scope, last } = row.dataset
          const v = read(row)
          row.innerHTML = contents(controls(key, v, scope, last))
          if (scope === 'draft') {
            draft.pmProfile = v
          }
        }
        target.textContent = `已读取 ${data.catalog.models.length} 个型号`
      } catch (err) {
        target.textContent = err.message
      } finally {
        el.disabled = false
      }
    }
  }
  return { controls, label, fallback, handle, actions, meeting, save, settings, source, read }
})()
