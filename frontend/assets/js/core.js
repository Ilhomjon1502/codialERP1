/* Keshdagi ma'lumotlar, ruxsatlar va nomlar. Haqiqiy hisob-kitob va tekshiruvlar serverda (backend, services.py fayllari). */
(function (A) {
  /* ================= Rollar va ruxsatlar ================= */
  A.ROLES = {
    ADMIN: 'Admin',
    BOSH_MENEJER: 'Bosh menejer',
    FILIAL_MENEJERI: 'Filial menejeri',
    ADMINISTRATOR: 'Administrator',
    ADMINISTRATOR_HISOBCHI: 'Administrator+Hisobchi',
    HISOBCHI: 'Hisobchi',
    USTOZ: 'Ustoz',
    YORDAMCHI: 'Yordamchi ustoz',
    USTOZ_YORDAMCHI: 'Ustoz+Yordamchi',
    MARKETOLOG: 'Marketolog',
    BOSHQA: 'Boshqa',
    ASOSCHI: 'Asoschi',
  };
  A.SECTIONS = [
    ['dashboard', 'Bosh sahifa'], ['leads', 'Lidlar'], ['contracts', 'Shartnomalar'], ['payments', "To'lovlar"],
    ['debtors', 'Qarzdorlar'], ['attendance', 'Davomatlar'], ['profit', 'Foyda'],
    ['expenses', 'Xarajatlar'], ['export', 'Shartnoma yuklash'], ['groupAnalysis', 'Guruhlar tahlili'], ['groups', 'Guruhlar'],
    ['approvals', 'Tasdiqlashlar'], ['salaries', 'Oyliklar'], ['transfers', 'Ichki pul oqimi'],
    ['creditors', 'Tashqi pul oqimi'], ['exchange', 'Pul ayirboshlash'], ['accounts', "G'aznalar"], ['evaluations', 'Baholash'],
    ['parentCalls', 'Ota-onalar bilan aloqa'], ['settings', 'Sozlamalar'], ['ai', 'AI yordamchi'], ['audit', 'Audit tarixi'], ['stats', 'Statistika'],
  ];

  /* ================= Kesh (server ma'lumotlari) ================= */
  const COLLECTIONS = [
    'branches', 'users', 'roles', 'courses', 'rooms', 'dayPatterns', 'lessonTimes', 'coursePrices', 'lessonFreqs', 'kpiRates',
    'discountTypes', 'expenseCats', 'leadSources', 'accounts', 'attendanceStatuses',
    'parents', 'students', 'leads', 'leadComments', 'groups', 'contracts', 'attendance', 'makeups',
    'payments', 'transfers', 'exchanges', 'expenses', 'creditors', 'creditorTx', 'creditorComments',
    'salaryAssign', 'salaryPayouts', 'evaluations', 'parentCalls', 'audit',
  ];
  A.emptyStore = () => Object.assign(Object.fromEntries(COLLECTIONS.map((c) => [c, []])), { me: null, currentUser: null, edit_days: {} });
  A.S = A.emptyStore();
  A.version = 0;
  A.today = () => A.realToday();

  const memo = new Map();
  A.memo = (key, fn) => {
    const m = memo.get(key);
    if (m && m.v === A.version) return m.val;
    const val = fn();
    memo.set(key, { v: A.version, val });
    return val;
  };

  /* ================= Joriy foydalanuvchi va ruxsat ================= */
  A.me = () => (A.S.me ? A.S.users.find((u) => u.id === A.S.currentUser) || A.S.me : null);
  A.role = () => (A.me() || {}).role;
  A.roleRec = (code) => A.S.roles.find((r) => r.code === code);
  A.can = (section, op = 'v') => {
    const r = A.roleRec(A.role());
    return !!(r && (r.perms[section] || '').includes(op));
  };
  A.isTop = () => ['ADMIN', 'BOSH_MENEJER'].includes(A.role());
  A.isTeacherRole = () => ['USTOZ', 'YORDAMCHI', 'USTOZ_YORDAMCHI'].includes(A.role());
  A.isOwner = () => ['ADMIN', 'BOSH_MENEJER', 'ASOSCHI'].includes(A.role()); // Foyda va Statistika
  A.isManager = () => ['ADMIN', 'BOSH_MENEJER', 'FILIAL_MENEJERI'].includes(A.role());

  /** Tahrirlash muddati (kun) serverdan: null — cheklovsiz, 0 — faqat bugun, -1 — mumkin emas */
  A.editDays = (role, section) => {
    const d = ((A.S.edit_days || {})[role] || {})[section];
    return d === null ? Infinity : d === undefined ? -1 : d;
  };
  A.editRule = (role, section) => {
    const d = A.editDays(role, section);
    return d === Infinity ? 'cheklovsiz' : d === 0 ? 'faqat bugun' : d < 0 ? "yo'q" : `oxirgi ${d} kun`;
  };
  /** Yozuvni tahrirlash mumkinmi: {ok, why} */
  A.canEdit = (section, rec, dateField = 'date', op = 'e') => {
    if (!A.can(section, op)) return { ok: false, why: "Sizning rolingizda bu amalga ruxsat yo'q" };
    if (rec.locked && !A.isTop()) return { ok: false, why: "Tasdiqlangan yozuvni faqat Admin va Bosh menejer o'zgartiradi" };
    const days = A.editDays(A.role(), section);
    if (days === Infinity) return { ok: true };
    let d = rec[dateField] || rec.created_at || A.today();
    if (typeof d === 'number' || (typeof d === 'string' && d.length > 10)) d = A.iso(new Date(d)); // vaqt belgisi yoki ISO datetime
    const diff = A.diffDays(d, A.today());
    if (diff > days) return { ok: false, why: `Tahrirlash muddati o'tgan (${A.editRule(A.role(), section)})` };
    return { ok: true };
  };

  /* ================= Ma'lumot doirasi ================= */
  A.branchIds = () => (A.isTop() ? A.S.branches.map((b) => b.id) : (A.me() || {}).branches || []);
  A.inScope = (rec) => A.branchIds().includes(rec.branch) || rec.created_by === A.S.currentUser;

  A.rows = (coll) => (A.S[coll] || []).filter((x) => !x.deleted);
  A.get = (coll, id) => (A.S[coll] || []).find((x) => x.id === id);

  /** Guruhlar serverdan doira bo'yicha keladi (ustozga — o'z guruhlari, CLAUDE.md 6.3) */
  A.myGroupIds = () => A.rows('groups').map((g) => g.id);

  A.vis = (coll) => {
    const rows = A.rows(coll);
    const me = A.S.currentUser;
    const r = A.role();
    if (['groups'].includes(coll)) return rows;
    if (['contracts', 'parentCalls'].includes(coll) && A.isTeacherRole()) {
      const ids = A.myGroupIds();
      return rows.filter((x) => ids.includes(x.group) || x.created_by === me);
    }
    if (coll === 'attendance' && A.isTeacherRole()) {
      const ids = A.myGroupIds();
      return rows.filter((a) => ids.includes(a.group) || a.teacher === me || a.supporter === me);
    }
    if (['salaryAssign', 'salaryPayouts', 'kpiRates'].includes(coll)) {
      if (A.isTop()) return rows;
      if (r === 'FILIAL_MENEJERI' || (coll === 'salaryPayouts' && A.can('salaries', 'a'))) return rows.filter((x) => A.branchIds().includes(x.branch));
      return rows.filter((x) => x.user === me);
    }
    if (['transfers', 'exchanges', 'creditors', 'creditorTx', 'accounts'].includes(coll)) return rows;
    if (rows.length && rows[0].branch === undefined) return rows;
    return rows.filter(A.inScope);
  };

  /* ================= Nomlar ================= */
  A.userName = (id) => (A.get('users', id) || {}).full_name || '—';
  A.courseName = (id) => (A.get('courses', id) || {}).name || '—';
  A.patternName = (id) => (A.get('dayPatterns', id) || {}).name || '—';
  A.timeName = (id) => {
    const t = A.get('lessonTimes', id);
    return t ? `${t.start} - ${t.end}` : '—';
  };
  A.roomName = (id) => (A.get('rooms', id) || {}).name || '—';
  A.accName = (id) => (A.get('accounts', id) || {}).name || '—';
  A.branchName = (id) => (A.get('branches', id) || {}).name || '—';
  A.sourceName = (id) => (A.get('leadSources', id) || {}).name || '—';
  A.groupName = (g) => {
    g = typeof g === 'string' ? A.get('groups', g) : g;
    return g ? `${A.courseName(g.course)} / #${g.number}` : '—';
  };
  A.studentName = (s) => {
    s = typeof s === 'string' ? A.get('students', s) : s;
    return s ? `${s.first_name} ${s.last_name} ${s.father_name}`.trim() : '—';
  };
  A.contractName = (c) => {
    c = typeof c === 'string' ? A.get('contracts', c) : c;
    return c ? `${A.studentName(c.student)} №${c.number}` : '—';
  };
  A.CASH = { CASH: 'Naqd', CARD: 'Karta', BANK: 'Bank', ALL: 'Hammasi' };
  A.LEAD_STATUSES = {
    1: "Qayta bog'lanishga", 2: 'Yangi guruhga kutyapti', 3: 'Sinov darsga yozildi', 4: 'Sinov darsga qatnashdi',
    5: "O'qishni boshladi", 6: "Ma'qul kelmadi", 7: "Ma'qul kelmadi (Sifatsiz)", 8: "Keyinroq o'qiydi",
  };
  A.ATT = { 1: 'Keldi', 0: 'Sababli', X: 'Besabab', '-': 'Nofaol' };
  A.STOP_REASONS = ['Kursni tamomladi', 'Moliyaviy qiyinchilik', 'Dars sifatidan qoniqmadi', 'Markaz sharoiti yoqmadi', "Chetlashtirildi - o'zlashtirish past", 'Chetlashtirildi - xulqi yomon', "Kurs yoqmadi - Boshqa kursga o'tyapti", 'Boshqa'];
  A.stopText = (c) => (c.stop_note ? `${c.stop_reason}: ${c.stop_note}` : c.stop_reason || '');
  A.CONTACT = ["Bog'lanishga", 'Gaplashildi', "Tushib bo'lmadi", "Noto'g'ri raqam"];

  /* ================= Hisob-kitob servislari ================= */
  A.priceFor = (branch, course, ym) => {
    const list = A.rows('coursePrices').filter((p) => p.branch === branch && p.course === course && !p.min_age && p.effective_from <= ym);
    const p = A.sortBy(list, (x) => x.effective_from, true)[0];
    return p ? p.price : null;
  };
  A.freqRec = (branch, pattern, course, ym) => {
    const y = Number(ym.slice(0, 4)), m = Number(ym.slice(5, 7));
    return A.rows('lessonFreqs').find((f) => f.branch === branch && f.pattern === pattern && f.year === y && f.month === m && f.courses.includes(course));
  };
  /** 5.1 — faqat tasdiqlangan yozuv olinadi */
  A.freqFor = (branch, pattern, course, ym) => {
    const f = A.freqRec(branch, pattern, course, ym);
    return f && f.status === 'Tasdiqlangan' ? f.frequency : null;
  };
  A.rateFor = (branch, user, roleType, course, ym) => {
    const list = A.rows('kpiRates').filter((k) => k.branch === branch && k.user === user && k.role_type === roleType && k.course === course && k.effective_from <= ym);
    return A.sortBy(list, (x) => x.effective_from, true)[0] || null;
  };
  /** 5.2 va 5.3 — bitta davomat qatori uchun qarz va KPI */
  A.calcAtt = (a) => {
    const c = A.get('contracts', a.contract);
    const ym = A.ym(a.date);
    const price = A.priceFor(a.branch, a.course, ym);
    const freq = A.freqFor(a.branch, a.pattern, a.course, ym);
    const grant = c && c.type === 'Grant';
    a.no_freq = !freq;
    a.debt = a.status === '-' || grant || !price || !freq ? 0 : Math.round(price / freq);
    const kpi = (user, rt) => {
      if (!user || grant || a.status === 'X' || a.status === '-' || !freq || !price) return 0;
      const r = A.rateFor(a.branch, user, rt, a.course, ym);
      if (!r) return 0;
      return r.type === 'Foiz' ? Math.round(((r.percent / 100) * price) / freq) : Math.round(r.fixed / freq);
    };
    a.tkpi = kpi(a.teacher, 'USTOZ');
    a.skpi = kpi(a.supporter, 'YORDAMCHI');
  };
  A.recalcAll = () => A.S.attendance.forEach(A.calcAtt);
  /** 5.5 — qayta hisoblash */
  A.recalc = (pred) => {
    let n = 0;
    for (const a of A.S.attendance) if (!a.deleted && pred(a)) { A.calcAtt(a); n++; }
    return n;
  };

  /** Statuslar serverda hisoblanadi (Faol / Rejada / Nofaol); `on` berilsa — shu sana uchun */
  A.contractStatus = (c, on) => {
    if (!on && c.status) return c.status;
    const t = on || A.today();
    if (c.end && c.end < t) return 'Nofaol';
    if (c.start > t) return 'Rejada';
    return 'Faol';
  };
  A.groupStatus = (g) => g.status || (g.start > A.today() ? 'Rejada' : !g.end || g.end >= A.today() ? 'Faol' : 'Nofaol');

  /** Qarz (balans) serverda hisoblanadi: boshlang'ich qoldiq + Σ dars narxi − Σ to'lov − Σ chegirma */
  A.debtOf = (cid) => ((typeof cid === 'object' ? cid : A.get('contracts', cid)) || {}).balance || 0;

  /** To'lish holati serverdan (guruh.fill): {n, cap, pct, free, label, cls}; pct — sig'im 0 bo'lsa null («—») */
  A.groupFill = (g) => {
    const f = g.fill || { n: 0, cap: 0, pct: null, free: 0, label: "Bo'sh", cls: 'red' };
    return { ...f, pct: f.pct || 0, pctText: f.pct === null ? '—' : A.pct(f.pct) };
  };
  A.hasLesson = (g, date) => {
    const p = A.get('dayPatterns', g.pattern);
    return !!p && p.weekdays.includes(A.isoWeekday(date)) && g.start <= date && (!g.end || g.end >= date);
  };
  /** Guruhning oxirgi davomat sanasi serverdan (last_att) */
  A.attendanceTaken = (gid, date) => { const g = A.get('groups', gid); return !!(g && g.last_att && g.last_att >= date); };
  /** M6 sahifalari uchun (keshdagi shartnomalar bo'yicha) */
  A.activeContractsOf = (gid) => A.rows('contracts').filter((c) => c.group === gid && A.contractStatus(c) === 'Faol');
  /** Guruhlar keshini serverdan yangilash (davomat, shartnoma o'zgargandan keyin) */
  A.reloadGroups = async () => { A.S.groups = await A.http.get('/groups/'); A.version++; };

  /* ---- G'azna: yagona pul harakatlari jurnali (CashMovement ledger) ---- */
  A.ledger = () =>
    A.memo('ledger', () => {
      const L = [];
      for (const p of A.rows('payments')) {
        if (!p.amount) continue;
        L.push({ account: p.cashbox, type: p.cash_type, amount: p.amount, date: p.date, src: "To'lov", ref: A.contractName(p.contract), confirmed: p.cash_type === 'CASH' || p.nc_status === 'Tasdiqlandi', id: p.id });
      }
      for (const e of A.rows('expenses')) L.push({ account: e.account, type: e.cash_type, amount: -(e.quantity * e.price), date: e.date, src: 'Xarajat', ref: e.name, confirmed: true, id: e.id });
      for (const s of A.rows('salaryPayouts')) L.push({ account: s.account, type: s.cash_type, amount: -s.amount, date: s.date, src: 'Oylik berish', ref: A.userName(s.user), confirmed: true, id: s.id });
      for (const t of A.rows('transfers')) {
        const ok = t.status === 'Tasdiqlandi';
        L.push({ account: t.sender, type: t.cash_type, amount: -t.amount, date: t.date, src: "O'tkazma (chiquvchi)", ref: '→ ' + A.accName(t.receiver), confirmed: ok, id: t.id });
        L.push({ account: t.receiver, type: t.cash_type, amount: t.amount, date: t.date, src: "O'tkazma (kiruvchi)", ref: '← ' + A.accName(t.sender), confirmed: ok, id: t.id });
      }
      for (const x of A.rows('exchanges')) {
        L.push({ account: x.account, type: x.from_type, amount: -x.amount, date: x.date, src: 'Ayirboshlash', ref: `${A.CASH[x.from_type]} → ${A.CASH[x.to_type]}`, confirmed: true, id: x.id });
        L.push({ account: x.account, type: x.to_type, amount: x.amount_to, date: x.date, src: 'Ayirboshlash', ref: `${A.CASH[x.from_type]} → ${A.CASH[x.to_type]}`, confirmed: true, id: x.id });
      }
      for (const t of A.rows('creditorTx')) L.push({ account: t.account, type: t.cash_type, amount: -t.amount, date: t.date, src: 'Kreditor', ref: (A.get('creditors', t.creditor) || {}).name, confirmed: true, id: t.id });
      return A.sortBy(L, (x) => x.date, true);
    });
  A.baseType = (acc) => (acc.cash_type === 'ALL' ? 'CASH' : acc.cash_type);
  /** g'azna balansi = initial + Σ tasdiqlangan harakatlar */
  A.balance = (accId, type) => {
    const acc = A.get('accounts', accId);
    if (!acc) return 0;
    let b = !type || type === A.baseType(acc) ? acc.initial : 0;
    for (const m of A.ledger()) if (m.account === accId && m.confirmed && (!type || m.type === type)) b += m.amount;
    return b;
  };
  A.pendingOf = (accId) => A.sum(A.ledger().filter((m) => m.account === accId && !m.confirmed), 'amount');
  /** Pul qabul qila/chiqara oladigan g'aznalar: Admin va Bosh menejer — barcha faol g'aznalar, boshqalar — mas'ul bo'lganlari */
  A.myAccounts = () => A.rows('accounts').filter((a) => a.status === 'Faol' && a.responsible.includes(A.S.currentUser));

  /* ---- Oylik ---- */
  A.kpiAgg = () =>
    A.memo('kpiAgg', () => {
      const m = new Map();
      const add = (k, v) => m.set(k, (m.get(k) || 0) + v);
      for (const a of A.rows('attendance')) {
        const ym = A.ym(a.date);
        if (a.teacher) add(`T|${a.branch}|${a.teacher}|${ym}`, a.tkpi || 0);
        if (a.supporter) add(`S|${a.branch}|${a.supporter}|${ym}`, a.skpi || 0);
      }
      return m;
    });
  const ymOf = (y, m) => `${y}-${String(m).padStart(2, '0')}`;
  A.salaryBase = (sa) => {
    const ym = ymOf(sa.year, sa.month);
    const agg = A.kpiAgg();
    const tkpi = agg.get(`T|${sa.branch}|${sa.user}|${ym}`) || 0;
    const skpi = agg.get(`S|${sa.branch}|${sa.user}|${ym}`) || 0;
    const total = (sa.fixed || 0) + (sa.bonus || 0) + (sa.kpi || 0) + tkpi + skpi - (sa.fine || 0);
    const given = A.sum(A.rows('salaryPayouts').filter((p) => p.branch === sa.branch && p.user === sa.user && p.year === sa.year && p.month === sa.month), 'amount');
    return { tkpi, skpi, total, given };
  };
  /** carried — yillar oralig'ida ham (AppSheet'dagi xato tuzatilgan) */
  A.salaryCalc = (sa) => {
    const base = A.salaryBase(sa);
    const key = sa.year * 100 + sa.month;
    const prev = A.rows('salaryAssign').filter((x) => x.user === sa.user && x.branch === sa.branch && x.year * 100 + x.month < key);
    const carried = A.sum(prev, (x) => { const b = A.salaryBase(x); return b.total - b.given; });
    return { ...base, carried, final: base.total + carried - base.given };
  };

  /* ---- Lid ---- */

  /* ---- Tasdiqlashlar ---- */
  const ageDays = (rec) => A.diffDays(A.iso(new Date(rec.created_at)), A.today());
  A.canApproveDiscount = (p) => A.role() === 'ADMIN' || (A.role() === 'BOSH_MENEJER' && ageDays(p) <= 30);
  A.canApproveNoncash = (p) => {
    const r = A.role();
    if (r === 'ADMIN') return true;
    if (r === 'BOSH_MENEJER') return ageDays(p) <= 360;
    if (r === 'FILIAL_MENEJERI' && A.can('payments', 'p')) return ageDays(p) <= 7;
    return false;
  };
  A.canApproveTransfer = (t) => A.role() === 'ADMIN' || (A.get('accounts', t.receiver) || { responsible: [] }).responsible.includes(A.S.currentUser);
  A.canApproveMakeup = () => A.can('attendance', 'p');
  A.canApproveFreq = () => ['ADMIN', 'BOSH_MENEJER', 'FILIAL_MENEJERI'].includes(A.role());

  A.pending = () =>
    A.memo('pending:' + A.S.currentUser, () => {
      const pays = A.vis('payments');
      return {
        discounts: pays.filter((p) => p.disc_status === 'Tasdiqlashga'),
        noncash: pays.filter((p) => p.nc_status === 'Tasdiqlashga'),
        transfers: A.rows('transfers').filter((t) => t.status === 'Tasdiqlashga'),
        makeups: A.rows('makeups').filter((m) => m.status === 'Kutilmoqda' && (!A.isTeacherRole() || m.teacher === A.S.currentUser)),
        freqs: A.rows('lessonFreqs').filter((f) => f.status === 'Taklif' && A.branchIds().includes(f.branch)),
      };
    });
  /** Serverdan (A.reloadPending): faqat shu foydalanuvchi tasdiqlay oladiganlari */
  A.pendingCount = () => (A.S.pendingCounts || {}).total || 0;
})(window.App);
