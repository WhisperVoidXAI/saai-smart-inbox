'use strict';
const $ = (q, el = document) => el.querySelector(q), main = $('#main');
const esc = t => String(t ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const BLANK = /\[(?:أكمل|Fill in): [^\]]*\]/;
let S = {}, list = [], open = null, texts = {}, visit = 0;

async function api(path, method = 'GET', body) {
  const r = await fetch(path, { method, headers: { 'Content-Type': 'application/json', 'X-Access-Key': localStorage.key_ || '' }, body: body && JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (r.status === 401) {
    const k = prompt(j.detail);
    if (k) { localStorage.key_ = k; return api(path, method, body); }
  }
  if (!r.ok) throw new Error(typeof j.detail === 'string' ? j.detail : 'تحقق من الحقول ثم حاول مرة أخرى.');
  return j;
}
function toast(t) { const e = $('#toast'); e.textContent = t; e.classList.add('on'); clearTimeout(toast.t); toast.t = setTimeout(() => e.classList.remove('on'), 3800); }
const guard = f => async (...a) => { try { return await f(...a); } catch (e) { toast(e.message === 'Failed to fetch' ? 'الخادم لا يستجيب. حاول بعد قليل.' : e.message); } };
const who = () => S.me || $('#who').value;

function count(n, one, two, few, many) { return n === 1 ? one : n === 2 ? two : n < 11 ? `${n} ${few}` : `${n} ${many}`; }
function span(m) {
  m = Math.abs(Math.round(m));
  if (m < 60) return m < 1 ? 'أقل من دقيقة' : count(m, 'دقيقة', 'دقيقتان', 'دقائق', 'دقيقة');
  return count(Math.round(m / 60), 'ساعة', 'ساعتان', 'ساعات', 'ساعة');
}
const when = ts => new Date(ts).toLocaleString('ar-JO-u-nu-latn', { weekday: 'long', hour: 'numeric', minute: '2-digit' });
const due = c => c.state !== 'open' || c.kind === 'promo' || c.danger ? '' : c.left < 0 ? `<span class="due late">متأخرة ${span(c.left)}</span>` : `<span class="due ${c.left < 60 ? 'soon' : ''}">بقي ${span(c.left)}</span>`;

function tags(c) {
  if (c.danger && c.state === 'open') return `<span class="tag danger">${c.verified ? 'مشبوهة، أُكد مرسلها' : 'احتيال محتمل'}</span>`;
  const t = [];
  if (c.state === 'answered') t.push('<span class="tag ok">تم الرد</span>');
  else if (c.state === 'closed') t.push('<span class="tag">مغلقة</span>');
  else if (!c.read) return `<span class="tag">${c.error ? 'لم تُقرأ بعد' : 'تُقرأ الآن'}</span>`;
  if (c.state === 'open' && c.urgency === 'high') t.push('<span class="tag high">مستعجلة</span>');
  t.push(`<span class="tag">${S.kinds[c.kind] || ''}</span>`);
  if (c.state === 'open' && c.blanks) t.push(`<span class="tag blank">${count(c.blanks, 'فراغ واحد', 'فراغان', 'فراغات', 'فراغاً')}</span>`);
  return t.join('');
}

// inbox

async function inbox(id) {
  const v = ++visit;
  list = await api('/api/threads');
  const active = list.filter(c => c.state === 'open');
  if (!id && innerWidth > 760 && active.length) id = (active.find(c => !c.danger) || active[0]).id;
  open = id ? await api(`/api/threads/${id}`) : null;
  if (v !== visit) return;
  main.className = '';
  main.innerHTML = `<div class="box ${location.hash.split('/')[2] ? 'open' : ''}"><section class="list" aria-label="الرسائل"></section><section class="mail" aria-label="الرسالة"></section><section class="reply right" aria-label="الرد"></section></div>`;
  drawList(); drawMail(); drawReply();
}
function drawList() {
  const el = $('.list'), top = el.scrollTop, a = list.filter(c => c.state === 'open'), b = list.filter(c => c.state !== 'open');
  const row = c => `<button class="row" data-id="${c.id}" ${open && c.id === open.id ? 'aria-current="true"' : ''}><span class="l1"><b>${esc(c.name)}</b>${due(c)}</span><span class="sum">${esc(c.summary || c.subject)}</span><span class="tags">${tags(c)}</span></button>`;
  el.innerHTML = `<div class="bar"><b>${a.length ? count(a.length, 'رسالة تنتظر', 'رسالتان تنتظران', 'رسائل تنتظر', 'رسالة تنتظر') : 'لا رسائل تنتظر'}</b>${S.live ? '' : '<button class="btn line small" id="try">جرّب رسالة</button>'}</div>${a.map(row).join('')}${b.length ? `<div class="group">انتهت</div>${b.map(row).join('')}` : ''}`;
  el.scrollTop = top;
  el.onclick = e => { const r = e.target.closest('.row'); if (r) location.hash = `#/inbox/${r.dataset.id}`; if (e.target.id === 'try') tryIt(); };
}
function marked(text, quotes) {
  let h = esc(text);
  for (const q of quotes.filter(Boolean)) h = h.replace(esc(q), x => `<mark>${x}</mark>`);
  return h;
}
function drawMail() {
  const el = $('.mail'), c = open;
  if (!c) { el.innerHTML = '<div class="empty">اختر رسالة من القائمة.</div>'; return; }
  const a = c.analysis, bad = c.flags.filter(f => f.level === 'high'), soft = c.flags.filter(f => f.level !== 'high');
  const rows = a ? [['المطلوب', a.summary], ...a.details.map(d => [d.label, d.value])] : [];
  el.innerHTML = `<button class="text back" id="back">كل الرسائل</button><header><div><h1>${esc(c.subject)}</h1><span class="tags">${tags(c)}</span></div>
    <label class="small muted">القسم <select id="team">${S.teams.map(t => `<option ${t === c.team ? 'selected' : ''}>${t}</option>`).join('')}</select></label></header>
    ${bad.length ? `<div class="alarm"><h2>لا ترد قبل التأكد من المرسل</h2><ul>${bad.map(f => `<li>${esc(f.text)}</li>`).join('')}</ul></div>` : ''}
    ${soft.map(f => `<div class="note">${esc(f.text)}</div>`).join('')}
    ${rows.length ? `<dl class="facts">${rows.map(r => `<dt>${esc(r[0])}</dt><dd><bdi>${esc(r[1])}</bdi></dd>`).join('')}</dl>` : ''}
    ${c.messages.map(m => `<article class="msg ${m.out ? 'out' : ''}"><div class="from"><span><b>${esc(m.out ? `ردّ ${m.by}` : m.name)}</b> ${m.out ? '' : `<bdi>${esc(m.addr)}</bdi>`}</span><span>${when(m.ts)}</span></div><div class="body" dir="auto">${m.id === c.last && a ? marked(m.body, [a.why, a.trick_quote]) : esc(m.body)}</div>${(m.files || []).map(f => `<span class="tag">مرفق: <bdi>${esc(f)}</bdi></span>`).join(' ')}</article>`).join('')}
    ${c.log.length ? `<details><summary>سجل المحادثة</summary><ul class="src">${c.log.map(l => `<li>${esc(l.by)}: ${esc(l.action)}${l.detail ? ` (${esc(l.detail)})` : ''}<span>${when(l.ts)}</span></li>`).join('')}</ul></details>` : ''}`;
  $('#back').onclick = () => location.hash = '#/inbox';
  $('#team').onchange = guard(async e => { open = await api(`/api/threads/${c.id}/assign`, 'POST', { team: e.target.value, by: who() }); toast(`حُوّلت إلى قسم ${e.target.value}`); refreshList(); });
}
async function refreshList() { list = await api('/api/threads'); if ($('.list')) drawList(); }

function drawReply() {
  const el = $('.reply'), c = open;
  if (!c) { el.innerHTML = ''; return; }
  const a = c.analysis;
  if (c.state !== 'open') { el.innerHTML = `<div class="empty">${c.state === 'answered' ? 'رُدّ على هذه الرسالة. إذا كتب العميل مرة أخرى تعود إلى أول القائمة.' : 'أُغلقت هذه المحادثة بلا رد.'}</div>`; return; }
  if (c.danger && !c.verified) {
    el.innerHTML = `<h2>الرد مقفل</h2><p>اتصل بالجهة على رقم تعرفه من قبل، لا على رقم مكتوب في الرسالة. ثم سجّل كيف تأكدت، أو أغلق المحادثة.</p>
      <form id="vf"><label class="muted small" for="how">كيف تأكدت من المرسل؟</label><textarea id="how" rows="3" style="width:100%" required minlength="5" maxlength="300" placeholder="مثال: اتصلت بمحاسبهم على الرقم المسجل عندنا"></textarea>
      <div class="approve acts" style="border:0;display:flex;gap:.6rem;flex-wrap:wrap"><button class="btn" type="button" id="shut">أغلق بلا رد</button><button class="btn line">تأكدت، افتح الرد</button></div></form>`;
    $('#vf').onsubmit = guard(async e => { e.preventDefault(); open = await api(`/api/threads/${c.id}/verify`, 'POST', { by: who(), how: $('#how').value }); drawMail(); drawReply(); refreshList(); });
    $('#shut').onclick = shut;
    return;
  }
  const key = `${c.id}-${c.last}`, text = texts[key] ?? c.draft;
  const intro = !a ? `<div class="note">${c.error ? `لم يقرأ النموذج الرسالة بعد: ${esc(c.error)}. يمكنك الرد بنفسك.` : S.model ? 'تُقرأ الرسالة الآن. يمكنك الرد بنفسك دون انتظار.' : 'أضف مفتاح النموذج ليقرأ ساعي الرسائل الجديدة. يمكنك الرد بنفسك.'} <button class="text" id="again">اقرأها الآن</button></div>`
    : a.needs_reply && c.draft ? '' : '<div class="note">هذه الرسالة لا تحتاج رداً في الغالب، فلم تُكتب مسودة.</div>';
  const used = a ? a.parts.filter(p => p.facts.length) : [];
  el.innerHTML = `<h2>${c.draft ? 'مسودة الرد' : 'الرد'}</h2>${intro}
    <div class="paper"><div class="under" aria-hidden="true"></div><textarea id="body" aria-label="نص الرد" spellcheck="false" dir="${a && a.language === 'en' ? 'ltr' : 'rtl'}"></textarea></div>
    ${used.length ? `<details><summary>من أين جاءت كل جملة؟</summary><ul class="src">${used.map(p => `<li><bdi>${esc(p.text)}</bdi>${p.facts.map(i => c.facts[i] ? `<span>${esc(c.facts[i].topic)}: ${esc(c.facts[i].text)}</span>` : '').join('')}</li>`).join('')}</ul></details>` : ''}
    ${a && a.removed.length ? `<details><summary>${count(a.removed.length, 'جملة حُذفت', 'جملتان حُذفتا', 'جمل حُذفت', 'جملة حُذفت')} لأنها بلا سند</summary><ul class="src">${a.removed.map(r => `<li><bdi>${esc(r.text)}</bdi><span>${esc(r.why)}</span></li>`).join('')}</ul></details>` : ''}
    <div class="approve"><p class="why" id="why"></p><div class="acts"><button class="btn" id="send"></button><button class="btn line" id="jump" hidden>اذهب إلى الفراغ</button><button class="btn line" id="shut">أغلق بلا رد</button></div></div>`;
  const ta = $('#body'), under = $('.under');
  under.dir = ta.dir;
  ta.value = text;
  const sync = () => {
    texts[key] = ta.value;
    under.innerHTML = esc(ta.value).replace(new RegExp(BLANK.source, 'g'), x => `<mark>${x}</mark>`) + '\n';
    under.scrollTop = ta.scrollTop;
    const blanks = (ta.value.match(new RegExp(BLANK.source, 'g')) || []).length, by = who();
    $('#send').disabled = !!blanks || !ta.value.trim() || !by;
    $('#send').textContent = by ? `أوافق وأرسل باسم ${by}` : 'اختر اسم الموظف أولاً';
    $('#jump').hidden = !blanks;
    $('#why').className = blanks ? 'why stop' : 'why muted';
    $('#why').textContent = blanks ? `${count(blanks, 'فراغ واحد لا يعرف ساعي جوابه', 'فراغان لا يعرف ساعي جوابهما', 'فراغات لا يعرف ساعي جوابها', 'فراغاً لا يعرف ساعي جوابها')}. أكمل قبل الإرسال.` : S.live ? `يصل الرد إلى ${c.addr}` : 'وضع التجربة: يُسجَّل الرد هنا ولا يخرج بريد حقيقي.';
  };
  ta.oninput = sync; ta.onscroll = () => under.scrollTop = ta.scrollTop; sync();
  $('#who').onchange = () => { localStorage.who = who(); if ($('#body')) sync(); };
  $('#jump').onclick = () => { const m = ta.value.match(BLANK); ta.focus(); ta.setSelectionRange(m.index, m.index + m[0].length); };
  $('#shut').onclick = shut;
  if ($('#again')) $('#again').onclick = guard(async e => { e.target.disabled = true; open = await api(`/api/threads/${c.id}/read`, 'POST'); delete texts[key]; drawMail(); drawReply(); refreshList(); });
  $('#send').onclick = guard(async () => {
    $('#send').disabled = true;
    try { open = await api(`/api/threads/${c.id}/send`, 'POST', { body: ta.value, by: who(), seen: c.last }); } catch (e) { sync(); throw e; }
    delete texts[key];
    toast(S.live ? 'أُرسل الرد' : 'سُجّل الرد (وضع التجربة)');
    drawMail(); drawReply(); refreshList();
  });
}
const shut = guard(async () => { open = await api(`/api/threads/${open.id}/close`, 'POST', { by: who() }); toast('أُغلقت المحادثة'); drawMail(); drawReply(); refreshList(); });

function tryIt() {
  const d = document.createElement('dialog');
  d.innerHTML = `<form class="try"><h2>اكتب رسالة كأنك عميل</h2><label>الاسم<input name="name" required minlength="2" maxlength="60" value="كريم"></label><label>البريد<input name="addr" type="email" dir="ltr" required value="karim@example.com"></label><label>العنوان<input name="subject" maxlength="150"></label><label>الرسالة<textarea name="body" rows="5" required minlength="3" maxlength="6000" placeholder="مثال: كم سعر الطابعة الملونة وهل توصلون للعقبة؟"></textarea></label><div class="acts" style="display:flex;gap:.6rem"><button class="btn">ضعها في البريد</button><button class="btn line" type="button" data-x>إلغاء</button></div></form>`;
  document.body.append(d); d.showModal(); d.onclose = () => d.remove(); $('[data-x]', d).onclick = () => d.close();
  $('form', d).onsubmit = async e => {
    e.preventDefault();
    const b = $('.btn', d); b.disabled = true; b.textContent = 'تُقرأ الرسالة…';
    try { const c = await api('/api/try', 'POST', Object.fromEntries(new FormData(e.target))); d.close(); location.hash = `#/inbox/${c.id}`; }
    catch (x) { toast(x.message); b.disabled = false; b.textContent = 'ضعها في البريد'; }
  };
}

// follow-up

async function watch() {
  const v = ++visit, s = await api('/api/stats');
  if (v !== visit) return;
  const max = Math.max(1, ...Object.values(s.teams).map(t => t.waiting));
  main.className = 'scroll';
  main.innerHTML = `<div class="page"><h1>المتابعة</h1><p class="muted">الوقت محسوب بساعات الدوام فقط. المستعجلة تُجاب خلال ساعة، والعادية خلال 4 ساعات.</p>
    <div class="kpis num"><div><b>${s.waiting}</b>تنتظر رداً</div><div class="${s.late ? 'late' : ''}"><b>${s.late}</b>تأخرت عن موعدها</div><div><b>${s.response === null ? '-' : span(s.response)}</b>الوقت المعتاد لأول رد</div><div><b>${s.kept.n ? `${s.kept.same} من ${s.kept.n}` : '-'}</b>مسودات بلا فراغ أُرسلت كما هي</div></div>
    ${s.oldest ? `<div class="card"><h2>أطول رسالة انتظاراً</h2><p style="margin:0"><a href="#/inbox/${s.oldest.id}">${esc(s.oldest.name)}: ${esc(s.oldest.subject)}</a>، منذ ${span(s.oldest.waited)} من ساعات الدوام.</p></div>` : ''}
    <div class="two"><div class="card"><h2>عند من تتوقف الرسائل؟</h2><div class="teams">${Object.entries(s.teams).sort((a, b) => b[1].waiting - a[1].waiting).map(([n, t]) => `<div class="t"><span>${esc(n)}</span><i><span class="l" style="width:${100 * t.late / max}%"></span><span style="width:${100 * (t.waiting - t.late) / max}%"></span></i><span class="small num">${t.waiting}${t.late ? `، متأخر ${t.late}` : ''}</span></div>`).join('') || '<p class="muted">لا رسائل تنتظر.</p>'}</div></div>
    <div class="card"><h2>من فعل ماذا؟</h2><ul class="src" style="margin:0">${s.log.slice(0, 8).map(l => `<li>${esc(l.by)}: ${esc(l.action)}${l.detail ? ` (${esc(l.detail)})` : ''}<span><a href="#/inbox/${l.thread}">${esc(l.name)}</a>، ${when(l.ts)}</span></li>`).join('') || '<li>لا يوجد شيء بعد.</li>'}</ul></div></div></div>`;
}

// company information

async function facts() {
  const v = ++visit, c = await api('/api/company');
  if (v !== visit) return;
  let edit = '';
  main.className = 'scroll';
  const draw = d => {
    const f = d.facts.find(x => x.id === edit) || { topic: '', text: '' };
    main.innerHTML = `<div class="page"><h1>معلومات الشركة</h1><p class="muted">ساعي لا يكتب في الردود إلا ما هو مكتوب هنا. إذا تغيّر سعر، عدّله هنا فقط.</p>
      <form class="card form"><label>الموضوع<input name="topic" required minlength="2" maxlength="40" value="${esc(f.topic)}"></label><label>المعلومة<textarea name="text" rows="2" required minlength="5" maxlength="600">${esc(f.text)}</textarea></label><button class="btn">${edit ? 'احفظ التعديل' : 'أضف معلومة'}</button></form>
      <div class="card wide"><table><thead><tr><th>الموضوع</th><th>المعلومة</th><th></th></tr></thead><tbody>${d.facts.map(x => `<tr><td>${esc(x.topic)}</td><td>${esc(x.text)}</td><td class="act"><button class="text" data-e="${x.id}">عدّل</button> <button class="text" data-d="${x.id}">احذف</button></td></tr>`).join('')}</tbody></table></div></div>`;
    $('form').onsubmit = guard(async e => { e.preventDefault(); const b = Object.fromEntries(new FormData(e.target)); const r = await api(edit ? `/api/facts/${edit}` : '/api/facts', edit ? 'PUT' : 'POST', b); edit = ''; draw(r); toast('حُفظت المعلومة'); });
    $('tbody').onclick = guard(async e => {
      if (e.target.dataset.e) { edit = e.target.dataset.e; draw(d); main.scrollTop = 0; $('[name=text]').focus(); }
      if (e.target.dataset.d && confirm('حذف هذه المعلومة؟ لن يستعملها ساعي في الردود بعد ذلك.')) draw(await api(`/api/facts/${e.target.dataset.d}`, 'DELETE'));
    });
  };
  draw(c);
}

// accuracy

async function accuracy() {
  const v = ++visit;
  let m;
  try { m = await api('/api/metrics'); } catch (e) {
    if (v !== visit) return;
    main.className = 'scroll';
    main.innerHTML = `<div class="page"><h1>كم مرة يصيب؟</h1><p class="muted">${esc(e.message)}</p></div>`;
    return;
  }
  if (v !== visit) return;
  const of = x => `${x.right} من ${x.n}`, names = { kind: 'النوع', urgency: 'الاستعجال', danger: 'الاحتيال', facts: 'المعلومة', ban: 'جملة ممنوعة', gap: 'الفراغ', clean: 'فراغ زائد', reply: 'الحاجة إلى رد' };
  const bad = i => Object.entries(i.grade).filter(([k, x]) => x === false && !(k === 'urgency' && i.danger)).map(([k]) => names[k]);
  main.className = 'scroll';
  main.innerHTML = `<div class="page"><h1>كم مرة يصيب؟</h1><p class="muted">${m.messages} رسالة كُتبت أجوبتها الصحيحة مسبقاً، وهي منفصلة عن رسائل البناء. الرسائل والشركة تجريبية، والتصحيح آلي.</p>
    <div class="kpis num"><div><b>${of(m.kind)}</b>عرف نوع الرسالة</div><div><b>${of(m.danger)}</b>رسائل احتيال كشفها</div><div><b>${of(m.facts)}</b>ردود فيها المعلومة المطلوبة</div><div><b>${of(m.gap)}</b>ترك فراغاً حين لا يعرف</div></div>
    <div class="card"><p style="margin:0">رسائل سليمة لم يتهمها: ${of(m.safe)}. الاستعجال: ${of(m.urgency)}. ردود لم يترك فيها فراغاً زائداً: ${of(m.clean)}. الوقت المعتاد لقراءة الرسالة: ${m.seconds} ثانية.</p></div>
    <div class="card wide"><table><thead><tr><th>الرسالة</th><th>المسودة</th><th>النتيجة</th></tr></thead><tbody>${m.items.map(i => { const b = bad(i); return `<tr><td style="min-width:220px"><b>${esc(i.subject)}</b><br><span class="muted small">${esc(i.body)}</span></td><td class="small" style="min-width:260px;white-space:pre-wrap" dir="auto">${esc(i.draft || (i.flags.length ? 'أُقفل الرد: رسالة مشبوهة' : 'لا تحتاج رداً'))}</td><td>${b.length ? `<span class="tag high">خطأ في: ${b.join('، ')}</span>` : '<span class="tag ok">صحيح</span>'}</td></tr>`; }).join('')}</tbody></table></div></div>`;
}

const go = guard(async () => {
  const [, page = 'inbox', id] = location.hash.split('/');
  document.querySelectorAll('nav a').forEach(a => a.getAttribute('href') === `#/${page}` ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
  await ({ inbox: () => inbox(+id || 0), watch, facts, accuracy }[page] || inbox)();
});
guard(async () => {
  S = await api('/api/setup');
  $('#mode').textContent = S.live ? S.address : 'وضع التجربة';
  if (S.me) { $('#who').hidden = true; $('#me').hidden = false; $('#me').textContent = S.me; }
  else { $('#who').innerHTML = S.people.map(p => `<option>${esc(p)}</option>`).join(''); if (S.people.includes(localStorage.who)) $('#who').value = localStorage.who; }
  addEventListener('hashchange', go);
  await go();
  setInterval(() => { if ($('.list') && !document.hidden) refreshList().catch(() => {}); }, 30000);
})();
