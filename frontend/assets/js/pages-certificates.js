/* Codial ERP — Sertifikatlar (2026-12-17): tayyorlovchi ism, kurs va sanani tahrirlab, PDF'ni ko'rib chiqadi va tasdiqlaydi — raqam shunda beriladi.
   Berilgan sertifikatni o'quvchi/vasiy mijozlar botidagi «🎓 Sertifikat» tugmasi orqali yuklab oladi. Eski dastur raqamlari (1–319) o'zgarmagan. */
(function (A) {
  const esc = A.esc;
  const K = 'cert';
  const fd = (iso) => (iso ? iso.split('-').reverse().join('.') : '');
  const today = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };
  const cookie = (n) => { const c = document.cookie.split('; ').find((x) => x.startsWith(n + '=')); return c ? decodeURIComponent(c.slice(n.length + 1)) : ''; };
  const pdfUrl = (id, dl) => `/api/v1/certificates/${id}/pdf/${dl ? '?download=1' : ''}`;

  let list = { results: [], count: 0, pages: 1, page: 1 };
  let sum = { total: 0, next_number: 1, assets_ok: true, assets_missing: [] };

  A.page('certificates', {
    title: 'Sertifikatlar',
    section: 'certificates',
    async load() {
      const q = new URLSearchParams({ page: A.q(`${K}:page`, 1) });
      for (const k of ['search', 'course', 'year']) { const v = A.q(`${K}:${k}`, ''); if (v) q.set(k === 'search' ? 'q' : k, v); }
      [list, sum] = await Promise.all([A.http.get('/certificates/?' + q), A.http.get('/certificates/summary/')]);
    },
    render() {
      const top = A.can('certificates', 'e');
      const years = []; for (let y = new Date().getFullYear(); y >= 2023; y--) years.push([String(y), String(y)]);
      const courses = (A.S.courses || []).filter((c) => c.status !== 'Nofaol').map((c) => [c.name, c.name]);
      const warn = sum.assets_ok ? '' : `<div class="alert warn">${A.icon('alert')}<div><b>Sertifikat shabloni serverda o'rnatilmagan</b> (${esc(sum.assets_missing.join(', '))}), shuning uchun sertifikat berib bo'lmaydi. Dasturchiga ayting: <code>certificate_assets</code> buyrug'i.</div></div>`;
      const table = A.table([
        { h: '№', cls: 'num', f: (c) => `<b>${c.number}</b>` },
        { h: 'Ism familiya', f: (c) => `${esc(c.name)}${c.imported ? ` <span class="muted small" title="Eski sertifikat dasturidan ko'chirilgan">· eski</span>` : ''}${c.source === 'bot' ? ` ${A.badge('🤖 Botdan', 'orange')}` : ''}` },
        { h: 'Kurs', f: (c) => esc(c.course_name) },
        { h: 'Sana', f: (c) => fd(c.date) },
        { h: 'Shartnoma', f: (c) => (c.contract ? `<a href="#/contracts/${c.contract}">№${c.contract_number}</a><br><small class="muted">${esc(c.group_name)}</small>` : '<span class="muted">—</span>') },
        { h: 'Bergan', f: (c) => (c.created_by_name ? `${esc(c.created_by_name)}<br><small class="muted">${A.fdt(c.created_at)}</small>` : `<small class="muted">${A.fdt(c.created_at)}</small>`) },
        { h: '', f: (c) => `<a class="btn sm ghost" href="${pdfUrl(c.id)}" target="_blank" rel="noopener">📄 Ochish</a> <a class="btn sm ghost" href="${pdfUrl(c.id, true)}" title="Yuklab olish">⬇</a>
          ${top ? ` <button class="btn sm ghost" data-act="cert-edit" data-id="${c.id}" title="Tuzatish">✎</button> <button class="btn sm ghost" data-act="cert-del" data-id="${c.id}" title="O'chirish">🗑</button>` : ''}` },
      ], list.results, { empty: 'Sertifikat topilmadi' });
      return `${A.head('Sertifikatlar', `Jami <b>${A.num(sum.total)}</b> ta · keyingi raqam <b>№ ${sum.next_number}</b>. Sertifikatni shartnoma yoki guruh sahifasidan ham berish mumkin`,
        A.can('certificates', 'a') ? A.btn("Qo'lda sertifikat berish", 'cert-manual', { icon: 'plus', cls: 'ghost' }) : '')}
        ${warn}
        ${A.filterBar(K, [A.fSearch(K, 'Ism, kurs yoki raqam…'), A.fSelect(K, 'course', courses, 'Barcha kurslar'), A.fSelect(K, 'year', years, 'Barcha yillar')])}
        ${table}${A.pager(K, list)}`;
    },
  });

  /* ---------- Tuzatish va o'chirish (Admin, Bosh menejer) ---------- */
  const find = (id) => list.results.find((c) => String(c.id) === String(id));
  A.act['cert-edit'] = (el) => {
    const c = find(el.dataset.id);
    A.form({
      title: `Sertifikat № ${c.number} ni tuzatish`,
      values: { name: c.name, course_name: c.course_name, date: c.date },
      intro: '<p class="muted small">Raqam o\'zgarmaydi. PDF shu qiymatlar bilan qaytadan yasaladi.</p>',
      fields: [
        { name: 'name', label: 'Ism familiya', required: true },
        { name: 'course_name', label: 'Kurs nomi', required: true },
        { name: 'date', label: 'Sana', type: 'date', required: true },
      ],
      async onSubmit(x) {
        await A.http.patch(`/certificates/${c.id}/`, { name: x.name, course_name: x.course_name, date: x.date });
        A.toast('Saqlandi');
        A.refresh();
      },
    });
  };
  A.act['cert-del'] = async (el) => {
    const c = find(el.dataset.id);
    if (!(await A.confirm(`<b>№ ${c.number}</b> ${esc(c.name)} — ${esc(c.course_name)} sertifikatini o'chirasizmi? Raqam qayta berilmaydi, talaba botdan ham yuklab ololmaydi.`, "O'chirish", true))) return;
    try { await A.http.del(`/certificates/${c.id}/`); A.toast("O'chirildi"); A.refresh(); } catch (e) { A.toast(e.message, 'warn'); }
  };

  /* ---------- Berish oynasi: tayyor qiymatlar → tahrir → ko'rib chiqish → tasdiqlash ---------- */
  let st = null; // { rows, modal, prev }
  const names = () => (A.S.courses || []).filter((c) => c.status !== 'Nofaol').map((c) => c.name);
  const dupOf = (r) => (r.existing || []).find((e) => (e.course_name || '').toLowerCase() === (r.course_name || '').trim().toLowerCase());
  const prefer = (r) => !r.contract || r.status === 'Faol' || (r.status === 'Nofaol' && r.stop_reason === 'Kursni tamomladi');

  async function openIssue({ contracts, group, manual }) {
    let rows;
    if (manual) rows = [blank()];
    else {
      try { rows = await A.http.get(`/certificates/prefill/?${group ? `group=${group}` : `contracts=${contracts.join(',')}`}`); } catch (e) { return A.toast(e.message, 'warn'); }
      if (!rows.length) return A.toast("Bu guruhda shartnoma yo'q", 'warn');
      rows.forEach((r) => { r.on = prefer(r) && !dupOf(r); });
      if (contracts && contracts.length) rows.forEach((r) => { r.on = true; });
    }
    const m = A.modal({ title: 'Sertifikat berish', wide: true, body: '<div data-cert-body></div>', footer: '', onClose: () => { if (st && st.prev) URL.revokeObjectURL(st.prev); st = null; } });
    st = { rows, manual: !!manual, modal: m, prev: null, rename: false };
    m.el.addEventListener('input', onInput);
    m.el.addEventListener('change', onInput);
    draw();
    const first = rows.findIndex((r) => r.on);
    if (first >= 0) preview(first);
  }
  const blank = () => ({ contract: null, student_name: '', name: '', course_name: '', date: today(), status: '', existing: [], on: true });

  function draw() {
    const { rows, modal, manual } = st;
    const on = rows.filter((r) => r.on).length;
    const body = `
      <p class="muted small">Ism, kurs va sanani kerak bo'lsa shu yerning o'zida to'g'rilang. «👁» bilan PDF ko'rinishini tekshiring. <b>Raqam «Tasdiqlash» bosilganda beriladi</b> (keyingi raqam № ${sum.next_number}).</p>
      <div class="tbl-wrap"><table class="tbl cert-rows"><thead><tr><th></th><th>Talaba</th><th>Sertifikatdagi ism familiya</th><th>Kurs</th><th>Sana</th><th></th></tr></thead><tbody>
        ${rows.map((r, i) => {
          const d = dupOf(r);
          const badge = r.status ? A.badge(r.status === 'Nofaol' && r.stop_reason ? `Tugagan: ${r.stop_reason}` : r.status, r.status === 'Faol' ? 'green' : r.status === 'Nofaol' ? 'gray' : 'blue') : '';
          return `<tr class="${r.on ? '' : 'off'}"><td data-label=""><input type="checkbox" data-f="on" data-i="${i}" ${r.on ? 'checked' : ''}></td>
            <td data-label="Talaba">${r.contract ? `${esc(r.student_name)}<br>${badge}` : '<span class="muted">Qo\'lda</span>'}${d ? `<br><small class="t-orange">⚠ № ${d.number} (${fd(d.date)}) berilgan${d.source === 'bot' ? ' · botdan' : ''}</small>` : ''}${(r.existing || []).length && !d ? `<br><small class="muted">Oldingi: ${r.existing.map((e) => `№${e.number}`).join(', ')}</small>` : ''}${d && d.name && d.name.toLowerCase() !== (r.name || '').trim().toLowerCase() ? `<br><small class="muted">eski sertifikatda: «${esc(d.name)}»${d.source === 'bot' ? ' 🤖' : ''}</small>` : ''}</td>
            <td data-label="Ism familiya"><input class="f-input sm" data-f="name" data-i="${i}" value="${esc(r.name)}" maxlength="120" placeholder="Ism Familiya"></td>
            <td data-label="Kurs"><input class="f-input sm" data-f="course_name" data-i="${i}" value="${esc(r.course_name)}" maxlength="120" list="cert-courses" placeholder="Kurs nomi"></td>
            <td data-label="Sana"><input class="f-input sm" type="date" data-f="date" data-i="${i}" value="${esc(r.date)}"></td>
            <td data-label=""><button class="btn sm ghost" data-act="cert-prev" data-id="${i}" title="PDF ko'rinishi">👁</button></td></tr>`;
        }).join('')}
      </tbody></table></div>
      <datalist id="cert-courses">${names().map((n) => `<option value="${esc(n)}">`).join('')}</datalist>
      ${manual ? `<button class="btn sm ghost" data-act="cert-addrow">＋ Yana bitta</button>` : ''}
      ${rows.some((r) => r.contract) && A.can('contracts', 'e') ? `<label class="chk" style="display:block;margin:10px 0"><input type="checkbox" data-f="rename" ${st.rename ? 'checked' : ''}> Talaba kartochkasidagi ism va familiyani ham shunga o'zgartirish <span class="muted small">(birinchi so'z — ism, qolgani — familiya)</span></label>` : ''}
      <div class="cert-prev"><div class="muted small" data-cert-prevnote>${st.prev ? '' : "PDF ko'rinishi shu yerda chiqadi — qatordagi «👁» ni bosing."}</div>${st.prev ? `<iframe src="${st.prev}" title="Sertifikat ko'rinishi"></iframe>` : ''}</div>
      <div data-cert-err class="t-red small" style="margin-top:6px"></div>`;
    modal.el.querySelector('.modal-body').innerHTML = body;
    let foot = modal.el.querySelector('.modal-foot');
    if (!foot) { foot = document.createElement('div'); foot.className = 'modal-foot'; modal.el.appendChild(foot); }
    foot.innerHTML = `<button class="btn ghost" data-close>Bekor qilish</button><button class="btn primary" data-act="cert-ok" ${on ? '' : 'disabled'}>✅ Tasdiqlash va raqam berish${on > 1 ? ` (${on} ta)` : ''}</button>`;
  }

  function onInput(e) {
    const el = e.target.closest('[data-f]');
    if (!el || !st) return;
    const f = el.dataset.f;
    if (f === 'rename') { st.rename = el.checked; return; }
    const r = st.rows[Number(el.dataset.i)];
    if (f === 'on') {
      r.on = el.checked;
      if (e.type === 'change') draw(); // «Tasdiqlash» tugmasidagi son va qator rangi yangilanadi (preview saqlanadi)
      return;
    }
    r[f] = el.value;
  }

  async function preview(i) {
    const r = st.rows[i];
    if (!r.name.trim() || !r.course_name.trim() || !r.date) return A.toast('Ism, kurs va sanani kiriting', 'warn');
    let res;
    try {
      res = await fetch('/api/v1/certificates/preview/', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': cookie('csrftoken') },
        body: JSON.stringify({ name: r.name, course_name: r.course_name, date: r.date }) });
    } catch (e) { return A.toast("Server bilan aloqa yo'q", 'warn'); }
    if (!res.ok) { const d = await res.json().catch(() => null); return A.toast(A.errText(d, res.status), 'warn'); }
    if (!st) return;
    const url = URL.createObjectURL(await res.blob());
    if (st.prev) URL.revokeObjectURL(st.prev);
    st.prev = url;
    const box = st.modal.el.querySelector('.cert-prev');
    box.innerHTML = `<iframe src="${url}" title="Sertifikat ko'rinishi"></iframe>`;
    box.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }
  A.act['cert-prev'] = (el) => preview(Number(el.dataset.id));
  A.act['cert-addrow'] = () => { st.rows.push(blank()); draw(); };

  A.act['cert-ok'] = async (el) => {
    const chosen = st.rows.map((r, i) => ({ r, i })).filter((x) => x.r.on);
    const err = st.modal.el.querySelector('[data-cert-err]');
    const bad = chosen.find(({ r }) => r.name.trim().length < 3 || r.course_name.trim().length < 2 || !r.date);
    if (bad) { err.textContent = `«${bad.r.student_name || bad.r.name || 'Qo\'lda kiritilgan'}»: ism, kurs va sanani to'ldiring`; return; }
    err.textContent = '';
    const force = new Set();
    const skip = new Set();
    const nameFor = new Map();
    const send = async () => {
      const items = chosen.filter(({ i }) => !skip.has(i)).map(({ r, i }) => ({ contract: r.contract, name: nameFor.get(i) || r.name, course_name: r.course_name, date: r.date, force: force.has(i), rename_student: st.rename && !!r.contract }));
      if (!items.length) { A.toast('Hech qaysi sertifikat berilmadi'); return null; }
      el.disabled = true;
      try {
        return await A.http.post('/certificates/issue/', { items });
      } catch (e) {
        el.disabled = false;
        if (e.status === 409 && e.data && e.data.code === 'duplicate') {
          const dec = await askDuplicates(e.data.duplicates);
          if (!dec) return null;
          for (const d of e.data.duplicates) {
            const { i } = chosen[d.index];
            if (dec[d.index] === 'skip') skip.add(i);
            else { force.add(i); if (dec[d.index] === 'old') nameFor.set(i, d.old_name); }
          }
          return send();
        }
        err.textContent = e.data && e.data.items ? A.errText(Object.values(e.data.items)[0], e.status) : e.message;
        return null;
      }
    };
    const made = await send();
    if (!made) return;
    st.modal.close();
    done(made);
    A.refresh();
  };

  /* Avval sertifikati borlar uchun so'rov oynasi: xodim har biri uchun hal qiladi —
     eski sertifikatdagi ism bilan yangisini berish, hozir yozilgan ism bilan berish yoki bermaslik. Qaytaradi: {index: 'old'|'new'|'skip'} yoki null (bekor). */
  function askDuplicates(dups) {
    return new Promise((resolve) => {
      let settled = false;
      const same = (d) => d.old_name.trim().toLowerCase() === d.name.trim().toLowerCase();
      const row = (d) => `<div class="cert-dup" data-d="${d.index}">
        <div><b>${esc(d.name)}</b> — avval <b>№ ${d.number}</b> berilgan (${fd(d.date)})${d.source === 'bot' ? ' · 🤖 botdan (o\'quvchi o\'zi tasdiqlagan)' : ''}</div>
        <label class="chk"><input type="radio" name="dup${d.index}" value="skip" checked> Yangisi berilmasin</label>
        ${same(d) ? `<label class="chk"><input type="radio" name="dup${d.index}" value="new"> Baribir yana bitta berilsin (ism o'sha: «${esc(d.name)}»)</label>`
          : `<label class="chk"><input type="radio" name="dup${d.index}" value="old"> Eski sertifikatdagi ism bilan: <b>«${esc(d.old_name)}»</b></label>
             <label class="chk"><input type="radio" name="dup${d.index}" value="new"> Hozir yozilgan ism bilan: <b>«${esc(d.name)}»</b></label>`}
      </div>`;
      const m = A.modal({
        title: 'Sertifikati bor talabalar', wide: true,
        body: `<p>Bu talabalarga shu kurs bo'yicha sertifikat <b>avval berilgan</b>. Har biri uchun qaror qiling. Yangi sertifikatga yangi raqam beriladi.</p>
          <p class="small muted">Hammasiga: <a href="#" data-bulk="old">eski ism</a> · <a href="#" data-bulk="new">hozirgi ism</a> · <a href="#" data-bulk="skip">bermaslik</a></p>${dups.map(row).join('')}`,
        footer: '<button class="btn ghost" data-close>Bekor qilish</button><button class="btn primary" data-dup-ok>Davom etish</button>',
        onClose: () => { if (!settled) resolve(null); },
      });
      m.el.addEventListener('click', (e) => {
        const b = e.target.closest('[data-bulk]');
        if (b) {
          e.preventDefault();
          m.el.querySelectorAll('.cert-dup').forEach((box) => {
            const r = box.querySelector(`input[value="${b.dataset.bulk}"]`) || box.querySelector('input[value="new"]');
            if (r) r.checked = true;
          });
        }
        if (e.target.closest('[data-dup-ok]')) {
          const dec = {};
          m.el.querySelectorAll('.cert-dup').forEach((box) => { dec[box.dataset.d] = box.querySelector('input:checked').value; });
          settled = true;
          m.close();
          resolve(dec);
        }
      });
    });
  }

  function done(made) {
    const botNote = made.some((c) => c.student) ? "<p class=\"muted small\">Talaba (yoki vasiy) Telegram botda <b>🎓 Sertifikat</b> tugmasini bosib PDF'ni o'zi yuklab oladi (botga ulangan bo'lsa).</p>" : '';
    A.modal({
      title: made.length > 1 ? `${made.length} ta sertifikat berildi` : `Sertifikat № ${made[0].number} berildi`,
      body: `${botNote}<div class="tbl-wrap"><table class="tbl"><tbody>${made.map((c) => `<tr><td><b>№ ${c.number}</b></td><td>${esc(c.name)}<br><small class="muted">${esc(c.course_name)} · ${fd(c.date)}</small></td>
        <td><a class="btn sm" href="${pdfUrl(c.id)}" target="_blank" rel="noopener">📄 Ochish</a> <a class="btn sm ghost" href="${pdfUrl(c.id, true)}">⬇ Yuklab olish</a></td></tr>`).join('')}</tbody></table></div>`,
      footer: '<button class="btn primary" data-close>Yopish</button>',
    });
  }

  A.act['cert-manual'] = () => openIssue({ manual: true });
  A.act['cert-contract'] = (el) => openIssue({ contracts: [el.dataset.id] });
  A.act['cert-group'] = (el) => openIssue({ group: el.dataset.id });
})(window.App);
