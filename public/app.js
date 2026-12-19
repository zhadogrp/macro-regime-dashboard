(() => {
  const QC = { 复苏: '#2563eb', 过热: '#059669', 滞胀: '#d97706', 衰退: '#7c3aed' };
  const QS = ['复苏', '过热', '滞胀', '衰退'];
  const $ = (id) => document.getElementById(id);
  const isNum = (x) => typeof x === 'number' && isFinite(x);
  const f = (x, d = 2) => (isNum(x) ? x.toFixed(d) : '—');
  const pct = (x, d = 1) => (isNum(x) ? (x * 100).toFixed(d) + '%' : '—');
  const sgn = (x, d = 2, p = false) => (isNum(x) ? `<span class="${x > 0 ? 'pos' : x < 0 ? 'neg' : ''}">${x > 0 ? '+' : ''}${p ? (x * 100).toFixed(d) + '%' : x.toFixed(d)}</span>` : '<span class="muted">—</span>');
  const table = (el, head, rows) => { $(el).innerHTML = `<thead><tr>${head.map((h) => `<th>${h}</th>`).join('')}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join('')}</tr>`).join('')}</tbody>`; };
  Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
  Chart.defaults.font.size = 12;
  Chart.defaults.color = '#475569';
  const base = (extra = {}) => ({ responsive: true, maintainAspectRatio: false, animation: false, interaction: { mode: 'index', intersect: false },
    plugins: { legend: { labels: { boxWidth: 10, boxHeight: 10 } } }, scales: { x: { ticks: { maxTicksLimit: 8, autoSkip: true }, grid: { display: false } }, y: { grid: { color: '#eef2f7' } } }, elements: { point: { radius: 0 }, line: { borderWidth: 1.6, tension: 0.15 } }, ...extra });
  const strip = (el, arr, colors) => { $(el).innerHTML = arr.map((q) => `<i style="background:${colors[q] || '#e2e8f0'}" title="${q || '无'}"></i>`).join(''); };

  fetch('data.json', { cache: 'no-store' }).then((r) => r.json()).then(render).catch((e) => { $('meta').textContent = '数据加载失败：' + e; });

  function render(d) {
    const m1 = d.m1, m2 = d.m2, m3 = d.m3, m4 = d.m4, rr = d.regime, m6 = d.m6;
    $('meta').textContent = `更新 ${d.generated} · 宏观截至 ${m1.asof} · 市场截至 ${m3.latest_daily_date}`;
    const topP = QS.reduce((a, b) => (m1.probs[a] > m1.probs[b] ? a : b));
    const kp = [
      ['周期阶段', m1.quad, (topP === m1.quad ? `已确认 · 概率最高 ${pct(m1.probs[topP], 0)}` : `已确认；${topP} 概率最高 ${pct(m1.probs[topP], 0)}，待确认`) + ` · 旧规则：${m1.quad_old}`, QC[m1.quad]],
      ['货币政策', m2.label, `泰勒缺口 ${f(m2.policy_gap)}pp · 分位 ${pct(m2.policy_pct, 0)}`, '#1e40af'],
      ['风险评分', f(m3.risk_score), '−1 偏防御 / +1 偏进攻', m3.risk_score >= 0 ? '#047857' : '#b91c1c'],
      ['利率状态', rr.current.split('·')[0], rr.current.split('·')[1] + ` · ${rr.current_date}`, '#0f766e'],
      ['TAA 验证', m6.taa_pass ? '通过' : '未通过', `PBO ${f(m6.pbo)} · ${m6.taa_pass ? '启用战术偏离' : '只执行SAA+风控'}`, m6.taa_pass ? '#047857' : '#b91c1c'],
    ];
    $('kpis').innerHTML = kp.map(([a, b, c, col]) => `<div class="kpi" style="border-top-color:${col}"><span>${a}</span><b>${b}</b><small>${c}</small></div>`).join('');

    // 模块一
    const s = m1.series;
    new Chart($('c1'), { type: 'line', data: { labels: s.t, datasets: [
      { label: '增长合成(3M平滑)', data: s.G, borderColor: '#2563eb' }, { label: '通胀合成(3M平滑)', data: s.I, borderColor: '#d97706' }, { label: 'OECD CLI−100', data: s.cli, borderColor: '#059669', borderDash: [4, 3] }] }, options: base() });
    strip('strip-new', s.quad, QC); strip('strip-old', s.quad_old, QC);
    $('qlegend').innerHTML = QS.map((q) => `<span><i style="background:${QC[q]}"></i>${q}</span>`).join('') + `<span>上：新规则（平均持续 ${m1.switch_new.mean_duration_m} 个月）· 下：旧规则（${m1.switch_old.mean_duration_m} 个月）</span>`;
    $('probs').innerHTML = QS.map((q) => `<div class="row"><span>${q}</span><div class="track"><div class="fill" style="left:0;width:${(m1.probs[q] * 100).toFixed(1)}%;background:${QC[q]}"></div></div><span class="num">${pct(m1.probs[q], 0)}</span></div>`).join('');
    const rows1 = [...Object.entries(m1.comp_g).map(([k, v]) => ['增长', k, f(v)]), ...Object.entries(m1.comp_i).map(([k, v]) => ['通胀', k, f(v) + '%'])];
    table('t1', ['维度', '分项', '数值'], rows1);
    const sw = m6.cli_sweep || [];
    table('t1w', ['CLI权重', '占增长合成', '夏普', '年化', '最大回撤', '年切换', '当前阶段'],
      sw.map((r) => [(r.default ? '▶ ' : '') + r.w, pct(r.share, 0), f(r.Sharpe), pct(r.CAGR, 1), pct(r.MaxDD, 1), f(r.switches_per_year), r.quad_now]));
    $('n1w').innerHTML = `其余 5 个增长分项权重均为 1。默认权重 ${m6.default_cfg.cli_w}（▶）为先验设定，不按回测择优；PBO 网格已包含 CLI 权重 1 与 2。OECD CLI 无历史版本，回测含修订带来的前视偏差。`;
    $('n1').innerHTML = `增长趋势 ${sgn(m1.G_tr)}（死区 ±${f(m1.G_band)}），通胀趋势 ${sgn(m1.I_tr)}（死区 ±${f(m1.I_band)}）。HLW产出缺口 ${sgn(m1.gap_hlw)}%（水平维度）。OECD领先指标 ${f(m1.oecd.value)}（${m1.oecd.asof}，月变化 ${sgn(m1.oecd.chg1)}，6个月 ${sgn(m1.oecd.chg6)}）→ OECD相位：<b>${m1.oecd.phase}</b>。1990年以来：新规则每年切换 ${m1.switch_new.switches_per_year} 次，旧规则 ${m1.switch_old.switches_per_year} 次。`;

    // 模块二
    new Chart($('c2'), { type: 'line', data: { labels: m2.series.t, datasets: [
      { label: '联邦基金利率', data: m2.series.ff, borderColor: '#0f172a' }, { label: '泰勒规则利率', data: m2.series.taylor, borderColor: '#2563eb', borderDash: [4, 3] }] }, options: base() });
    table('t2', ['指标', '数值'], [
      ['联邦基金利率（月均）', f(m2.ff) + '%'], ['核心PCE同比', f(m2.core_pce) + '%'], ['r*（HLW单边估计）', f(m2.rstar) + '%'],
      ['失业缺口（UNRATE − NROU）', sgn(m2.u_gap)], ['泰勒规则利率', f(m2.taylor) + '%'], ['政策缺口（实际 − 泰勒）', sgn(m2.policy_gap) + ' pp'],
      ['实际利率缺口（FF − 核心PCE − r*）', sgn(m2.real_gap) + ' pp'], ['缺口历史分位', pct(m2.policy_pct, 0) + ' → ' + m2.label], ['美联储总资产26周变化', sgn(m2.bs_26w) + '%']]);

    // 模块三
    new Chart($('c3'), { type: 'line', data: { labels: m3.series.t, datasets: [
      { label: 'NTFS(近似)', data: m3.series.NTFS, borderColor: '#0f766e' }, { label: '10Y−2Y', data: m3.series.S10_2Y, borderColor: '#94a3b8' },
      { label: 'EBP', data: m3.series.ebp, borderColor: '#b91c1c' }] }, options: base() });
    $('rbars').innerHTML = Object.entries(m3.components).map(([k, v]) => {
      const w = isNum(v) ? Math.abs(v) * 50 : 0, left = isNum(v) && v < 0 ? 50 - w : 50;
      return `<div class="row"><span>${k}</span><div class="track"><div class="mid"></div><div class="fill" style="left:${left}%;width:${w}%;background:${v >= 0 ? '#047857' : '#b91c1c'}"></div></div><span class="num">${f(v)}</span></div>`;
    }).join('') + `<div class="row"><b>合成</b><div></div><b class="num">${f(m3.risk_score)}</b></div>`;
    const L = m3.latest_daily;
    table('t3', ['指标（' + m3.latest_daily_date + '）', '数值'], [
      ['NTFS ≈ (2×2Y − 1Y) − 3M', f(L.NTFS) + '%（分位 ' + pct(m3.ntfs_pct, 0) + '）'], ['10Y − 3M', f(L.S10_3M) + '%'], ['10Y − 2Y', f(L.S10_2Y) + '%'],
      ['10年实际收益率', f(L.DFII10) + '%'], ['10年盈亏平衡通胀', f(L.T10YIE) + '%'], ['EBP（月）', f(m3.ebp) + '%（分位 ' + pct(m3.ebp_pct, 0) + '）'],
      ['高收益债OAS', f(L.BAMLH0A0HYM2) + '%'], ['广义美元指数', f(L.DTWEXBGS, 1)]]);

    // 模块四
    table('t4', ['资产', '宏观分', '动量分', '综合', '12M收益', ...QS.map((q) => q + '期超额')], m4.assets.map((a) => [
      `${a.t} <span class="muted">${a.name}</span>`, sgn(a.macro), sgn(a.mom), `<b>${sgn(a.comp)}</b>`, sgn(a.ret12, 1, true), ...QS.map((q) => sgn(a.cond[q], 1, true))]));
    $('n4').innerHTML = `当前权重：宏观 ${pct(m4.w_macro, 0)} / 动量 ${pct(m4.w_mom, 0)}（扩展窗口平均IC：宏观 ${f(m4.mean_ic.macro, 3)}，动量 ${f(m4.mean_ic.mom, 3)}）。象限期超额为样本内年化（ETF上市以来），仅供参考。`;
    new Chart($('c4'), { type: 'line', data: { labels: m4.sbc_series.t, datasets: [{ label: '股债相关性', data: m4.sbc_series.v, borderColor: '#7c3aed', fill: { target: { value: 0 }, above: 'rgba(185,28,28,.12)', below: 'rgba(4,120,87,.12)' } }] },
      options: base({ plugins: { legend: { display: false } } }) });
    $('n4b').innerHTML = `最新 252日相关 ${sgn(m4.sbc_1y)}，36个月相关 ${sgn(m4.sbc_36m)}。通胀波动（核心CPI同比10年标准差）${f(m4.infl_vol)} vs 增长波动（工业生产同比）${f(m4.growth_vol)}。${m4.sbc_1y > 0 ? '相关为正：债券对股票的对冲作用减弱。' : '相关为负：债券仍有对冲作用。'}`;

    // 利率状态
    const labels = rr.transition.labels, pal = ['#0f766e', '#d97706', '#2563eb', '#be185d'];
    const RC = Object.fromEntries(labels.map((l, i) => [l, pal[i % pal.length]]));
    strip('strip-rr', rr.history.s, RC);
    $('rlegend').innerHTML = labels.map((l) => `<span><i style="background:${RC[l]}"></i>${l}（${pct(rr.dist[l], 0)}）</span>`).join('');
    table('t5', ['从 \\ 到', ...labels.map((l) => l.split('·')[0])], labels.map((l, i) => [l, ...rr.transition.m[i].map((v, j) => (i === j ? `<b>${pct(v, 0)}</b>` : pct(v, 0)))]));
    $('n5').innerHTML = `平均自转移概率：跳跃模型 <b>${pct(rr.persistence_new, 0)}</b>（4个状态，λ=${rr.lambda}，中位持续 ${rr.median_run_weeks} 周） vs 旧0.25阈值规则 <b>${pct(rr.persistence_old, 0)}</b>（${rr.old_states}个状态，同一数据）。状态定义使用全样本标准化，属描述性。`;
    const ast = ['SPY', 'IEF', 'GLD'];
    table('t5b', ['状态', ...ast.map((a) => a + ' 均值 (t)'), 'n'], labels.map((l) => [l, ...ast.map((a) => { const x = rr.forward13w[l][a]; return `${sgn(x.mean, 1, true)} <span class="muted">(${f(x.t, 1)})</span>`; }), rr.forward13w[l].SPY.n]));

    // 模块六
    const profs = Object.keys(m6.alloc);
    let cur = '均衡型', chart6;
    $('seg').innerHTML = profs.map((p) => `<button type="button" data-p="${p}" aria-pressed="${p === cur}">${p}</button>`).join('');
    $('gate').innerHTML = m6.taa_pass ? '<div class="note">TAA 通过验证：样本外夏普高于 SAA+风控 且 PBO&lt;0.5，推荐权重包含战术偏离。</div>'
      : `<div class="note bad"><b>TAA 未通过验证</b>：均衡档 SAA+TAA+风控 夏普 ${f(m6.bt['均衡型'].perf['SAA+TAA+风控'].Sharpe)} 低于 SAA+风控 ${f(m6.bt['均衡型'].perf['SAA+风控'].Sharpe)}，PBO=${f(m6.pbo)}（${m6.pbo_n}组参数）。推荐权重只执行 SAA+风控，战术偏离仅作参考列展示。</div>`;
    const draw = () => {
      const a = m6.alloc[cur], bt = m6.bt[cur];
      const tick = [...Object.keys(a.saa), 'BIL'];
      const names = { SPY: '美股大盘', EFA: '发达市场股票', IEF: '7-10年美债', TIP: '通胀保值债', GLD: '黄金', DBC: '大宗商品', BIL: '现金' };
      table('t6', ['资产', 'SAA风险预算', '推荐权重', '含TAA(参考)'], tick.map((t) => [`${t} <span class="muted">${names[t]}</span>`, t === 'BIL' ? '—' : pct(a.saa[t]), `<b>${pct(a.w[t])}</b>`, pct(a.w_taa[t])]));
      $('n6').innerHTML = `目标波动 ${pct(a.target_vol, 0)}，事前波动 ${pct(a.exante_vol)}；回撤预算 ${pct(a.dd_budget, 0)}，当前回撤 ${pct(a.dd)}（超过预算一半开始减仓）。协方差窗口 ${m6.cov_window}，收缩强度 δ=${f(m6.lw_delta)}。`;
      const ks = Object.keys(bt.nav).filter((k) => k !== 't');
      const col = { 'SAA+TAA+风控': '#1e40af', 'SAA+风控': '#0f766e', 风险预算SAA: '#94a3b8', '等权1/N': '#d97706', '60/40': '#0f172a' };
      if (chart6) chart6.destroy();
      chart6 = new Chart($('c6'), { type: 'line', data: { labels: bt.nav.t, datasets: ks.map((k) => ({ label: k, data: bt.nav[k], borderColor: col[k], borderDash: k === '60/40' ? [4, 3] : [] })) }, options: base() });
      table('t6b', ['组合', '年化收益', '波动', '夏普', '最大回撤', 'Calmar'], ks.map((k) => { const p = bt.perf[k]; return [k, pct(p.CAGR), pct(p.Vol), f(p.Sharpe), `<span class="neg">${pct(p.MaxDD)}</span>`, f(p.Calmar)]; }));
      $('n6b').innerHTML = `样本外区间 ${bt.nav.t[0]} 至 ${bt.nav.t[bt.nav.t.length - 1]}；策略年换手 ${f(bt.turnover_yr)} 倍，已扣成本 ${m6.cost_bp}bp/单边。60/40 在本区间受益于美股长牛，仅作参照。PBO 网格夏普前五：${m6.pbo_top.map((x) => f(x.sharpe)).join(' / ')}。`;
    };
    $('seg').addEventListener('click', (e) => { const b = e.target.closest('button'); if (!b) return; cur = b.dataset.p; $('seg').querySelectorAll('button').forEach((x) => x.setAttribute('aria-pressed', x.dataset.p === cur)); draw(); });
    draw();

    // 数据来源
    $('mode').textContent = `FRED 取数模式：${d.fred_mode}。发布滞后：月度宏观数据在参考月之后 1 个月月末才计入；HLW 季度估计约 5 个月后计入。`;
    table('t7b', ['项目', '主来源', '核验来源', '差异', '结果'], d.cross.map((c) => [c.item, c.a, c.b, isNum(c.diff) ? c.diff : '—', c.ok === true ? '<span class="tag ok">一致</span>' : c.ok === false ? '<span class="tag bad">不一致</span>' : '<span class="tag na">未核验</span>']));
    table('t7', ['代码', '名称', '来源', '频率', '最新观测', '发布滞后', '取数模式', '状态'], d.audit.map((a) => [a.id, a.name, a.source, a.freq, a.last, a.lag, a.mode, a.fresh ? '<span class="tag ok">新鲜</span>' : '<span class="tag bad">过期</span>']));
  }
})();
