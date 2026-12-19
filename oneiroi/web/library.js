'use strict'

window.OneiroiLibrary = (() => {
  const types = {
    all: '全部',
    goal: '项目目标',
    plan: '技术方案',
    flow: '代码与约定',
    report: '交付说明',
    lesson: '踩坑复盘',
    draft: '草稿'
  }
  const marks = { goal: 'todo', plan: 'arch', flow: 'dev', lesson: 'book', draft: 'paper' }
  const prefs = new Map()
  function filters() {
    if (!prefs.has(projectId)) {
      prefs.set(projectId, { kind: 'all', query: '', shown: 12, expanded: new Set() })
    }
    return prefs.get(projectId)
  }

  function allRows() {
    const items = (db.knowledge || []).slice()
    for (const t of db.topics) {
      if (t.sample) {
        continue
      }
      for (const d of t.drafts.toReversed()) {
        items.push({
          kind: 'draft',
          title: d.source,
          topic: t.id,
          version: d.version,
          owner: d.author,
          body: d.body,
          evidence: [t.title]
        })
      }
    }
    return items
  }
  function article(row, index) {
    const source = row.topic ? `${esc(row.topic)} · v${esc(row.version)}` : esc(db.project.title)
    const owner = row.owner ? `<span>${role(row.owner)}</span>` : ''
    const open = filters().expanded.has(index)
    const more = row.body.length > 185 || row.evidence.length > 3
    const body =
      open || !more ? row.body : row.body.length > 185 ? `${row.body.slice(0, 185)}…` : row.body
    const isAttempt = (s) => /^[0-9a-f]{32}$/.test(s)
    const isCommit = (s) => /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(s)
    const refs = row.evidence.slice().sort((a, b) => Number(isAttempt(a)) - Number(isAttempt(b)))
    const label = (s) =>
      isAttempt(s) ? `执行 ${s.slice(0, 10)}` : isCommit(s) ? `提交 ${s.slice(0, 10)}` : s
    const evidence = open ? refs : refs.slice(0, 3)
    return `<article class="library-row">
        <span class="library-mark">${icon(marks[row.kind] || 'paper')}</span>
        <div class="library-copy">
          <div class="library-meta"><span>${esc(types[row.kind])}</span>${owner}<span>${source}</span></div>
          <h2>${esc(row.title)}</h2>
          <p>${esc(body)}</p>
          ${evidence.length ? `<div class="library-refs">${evidence.map((item) => `<code title="${esc(item)}">${esc(label(item))}</code>`).join('')}</div>` : ''}
          <div class="library-links">
            ${more ? btn('library-expand', open ? '收起' : '展开全文', 'text', index) : ''}
            ${row.topic ? btn('topic', '查看来源', 'text', row.topic) : ''}
            ${row.kind === 'draft' ? '' : btn('library-ask', '问 PM', 'text', index)}
          </div>
        </div>
      </article>`
  }
  function contents() {
    const f = filters()
    const q = f.query.toLowerCase().trim()
    const rows = allRows()
      .map((row, index) => ({ row, index }))
      .filter(
        ({ row }) =>
          !q ||
          [types[row.kind], ...Object.values(row).flat()].some((v) =>
            String(v).toLowerCase().includes(q)
          )
      )
    const match = (r, k) => (k === 'all' ? r.row.kind !== 'draft' : r.row.kind === k)
    const filtered = rows.filter((r) => match(r, f.kind))
    return `<div class="library-types" role="group" aria-label="知识分类">
       ${Object.entries(types)
         .map(
           ([kind, name]) =>
             `<button data-a="library-filter" data-id="${kind}" aria-pressed="${f.kind === kind}">${name} <small>${rows.filter((r) => match(r, kind)).length}</small></button>`
         )
         .join('')}
      </div>
      ${f.kind === 'draft' ? '<p class="library-caption">草稿和历史材料仅供查阅，成员不会将其当作生效结论。</p>' : ''}
      ${
        filtered
          .slice(0, f.shown)
          .map(({ row, index }) => article(row, index))
          .join('') ||
        `<p class="library-empty">${q ? '没有匹配的内容。试试任务编号、成员或代码文件名。' : f.kind === 'lesson' ? '同一任务退回并通过验收后，会在这里记录解决过程。' : '这里还没有内容。任务在团队中推进后，知识会自动更新。'}</p>`
      }
      ${filtered.length > f.shown ? btn('library-more', '查看更多', 'outline') : ''}`
  }
  function page() {
    return `<section class="listpage library-page"><h1>团队知识库</h1>
      <p class="intro">从当前决策和已验收的交付中整理。暂停决策后，对应内容退出当前索引。</p>
      <input id="query" type="search" value="${esc(filters().query)}" placeholder="搜索方案、成员、文件或提交号" aria-label="搜索知识库">
      <div id="libraryRows">${contents()}</div></section>`
  }
  function filter(query) {
    const f = filters()
    if (f.query !== query) {
      Object.assign(f, { query, shown: 12 })
    }
    $('#libraryRows').innerHTML = contents()
  }
  function handle(action, id) {
    const f = filters()
    const index = Number(id)
    if (action === 'library-ask') {
      const item = allRows()[index]
      if (!item || item.kind === 'draft') {
        return
      }
      const key = item.topic ? `${item.topic} · v${item.version} ` : ''
      return window.OneiroiTalk.open(
        'pm',
        `关于 ${key}的${types[item.kind]}「${item.title.slice(0, 50)}${item.title.length > 50 ? '…' : ''}」，请结合当前证据说明它对接下来工作的影响。`
      )
    }
    if (action === 'library-more') {
      f.shown += 12
    }
    if (action === 'library-filter' && Object.hasOwn(types, id)) {
      Object.assign(f, { kind: id, shown: 12 })
    }
    if (action === 'library-expand') {
      if (f.expanded.has(index)) {
        f.expanded.delete(index)
      } else {
        f.expanded.add(index)
      }
    }
    filter(f.query)
  }
  return { page, filter, handle }
})()
