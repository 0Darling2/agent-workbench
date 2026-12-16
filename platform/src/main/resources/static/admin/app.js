/**
 * OpsIntel 管理端逻辑（阶段 7 / G7，Vue 3 全局构建，零编译；m09435 人性化翻新 v2）。
 *
 * 设计：
 * - 与 API 同源（platform :8080 静态目录伺服），fetch 直接相对路径，无 CORS 配置。
 * - 默认落「总览」页：一次并发拉六路数据拼 KPI，管理员打开第一眼就知道有没有待办。
 * - 每个 tab 惰性加载（switchTab 时才拉数据）；错误改右下 toast（fail-loud 但不打断视线）。
 * - 写操作（批准/拒绝/启停/故障注入）都是"人门"REST：管理权在人，不走 MCP（红线）；
 *   危险动作（拒绝/停用/注入故障）先过自定义确认框，防手滑。
 * - 决策台账/总览 15s 自动静默刷新：待批是时效性数据（通行证 600s 过期，晚看到=晚处理）。
 * - 评测读接口带 X-Contract-Version:1（契约②，EvalController 读写路径都验）。
 * - 2026-12-17 全量上锁：决策审批/台账、工具启停、故障注入、用户管理均需 admin 令牌
 *   （拦截器 401 + 控制器 role=admin 403）；j() 自动挂 adminToken，未登录时顶部亮登录卡。
 *   机器门 exposed/token 带 X-Contract-Version:1（契约头，不走 JWT）。
 */
const { createApp } = Vue;

// 工具名中文化（m09518：实际用户不懂英文）：代码标识仍展示在 <code> 里备查，旁边给中文别名
const TOOL_ZH = {
  search_docs: '制度检索', query_value: '库存查值', query_trend: '库存走势', query_rank: '周转排行',
  query_share: '库存占比', query_compare: '两仓对比', query_default: '安全库存', query_turnover: '周转天数',
  create_ticket: '创建工单', get_ticket: '工单查询', list_tickets: '工单列表',
  task: '派发子代理', start_async_research: '启动后台深研', check_async_task: '查深研进度',
  save_rule: '记住规则', list_rules: '查看规则', read_large_result: '取回长结果', read_skill: '加载技能',
  replan: '修改计划', build_report: '生成报告', publish_artifact: '发布交付物',
};
// 故障注入模式中文化（枚举值保留在 select 的 value 里，接口不变）
const FAULT_ZH = { NONE: '正常', DB_DOWN: '业务库不可用', SLOW: '慢查询' };

createApp({
  data() {
    return {
      tabs: [
        { id: 'overview',  ico: '📊', name: '总览' },
        { id: 'decisions', ico: '✅', name: '决策台账' },
        { id: 'registry',  ico: '🧰', name: '工具注册表' },
        { id: 'billing',   ico: '💰', name: '计费' },
        { id: 'presets',   ico: '🤖', name: 'Agent Presets' },
        { id: 'artifacts', ico: '📦', name: '交付物' },
        { id: 'debug',     ico: '🧪', name: '故障注入 / 评测' },
        { id: 'users',     ico: '👤', name: '用户管理' },
      ],
      tab: 'overview',
      // 各 tab 数据
      decisions: [],
      registry: [], exposed: [],
      billing: null, usageRows: [],
      presets: [],
      artifacts: [], artifactGroup: '',
      fault: {}, faultMode: 'NONE', faultSlowMs: 2000,
      evalRuns: [],
      // ---- 用户管理（裁决 m10281）：admin 令牌与门户令牌分键存（同源 localStorage 互不干扰）----
      users: [],
      adminToken: localStorage.getItem('opsintel_admin_token') || '',
      adminMe: null,                                     // {username,userId,role}，null=未登录（显示登录卡）
      admLogin: { username: 'admin', password: '' },     // 演示口令 admin123 是文档公开的，用户名预填省打字
      newU: { username: '', userId: '', password: '', role: 'user' },  // 建账号表单
      creating: false,                                   // 建账号按钮防连点（PBKDF2 21万轮要 ~0.1s）
      // 交互态：toast 队列 / 通行证模态 / 确认框（confirmState.resolve 由按钮回填）
      toasts: [], tokenModal: null, confirmState: null,
      // name → 中文 label 映射（m09518：前端少露英文；启动时拉一次，各页翻译用）
      presetMap: {},
    };
  },

  computed: {
    tabName() { return (this.tabs.find(t => t.id === this.tab) || {}).name || ''; },
    /** 每个 tab 一句话职责（header 副标题，帮新人理解这页管什么）。 */
    tabDesc() {
      return {
        overview:  '待办、成本、工具面、评测——一眼看全',
        decisions: 'L2 人工审批：批准签发一次性通行证，agent 带单号重试才执行',
        registry:  '工具启停：停用即从模型工具面消失并推送 engine 重载',
        billing:   '微元账本：总成本 / 单任务成本 / 按模型与 preset 分解',
        presets:   'agent 注册中心：工具白名单 + 模型档 + skills + 预算',
        artifacts: '沙箱产物台账：校验 / sha256 / 发布状态 / 下载',
        debug:     'G4 故障注入开关 + 183 题评测 run 历史',
        users:     '账号开户 / 停用（需 admin 令牌）：停用=登录被拒但历史数据完好，可逆',
      }[this.tab] || '';
    },
    pendingCount() { return this.decisions.filter(d => d.status === 'pending').length; },
    pendingDecisions() { return this.decisions.filter(d => d.status === 'pending'); },
    publishedCount() { return this.artifacts.filter(a => a.status === 'published').length; },
    /** 最近一次评测 run（按 created_at 取最大，列表接口不保证有序）。 */
    latestEval() {
      let best = null;
      for (const r of this.evalRuns) {
        if (!best || String(r.created_at || '') > String(best.created_at || '')) best = r;
      }
      return best;
    },
  },

  methods: {
    /** 统一 fetch 包装：非 2xx 抛错（错误信息进 toast），JSON 自动解析。
     *  adminToken 存在时自动挂 Authorization（决策/注册表/故障注入/用户管理已全量上锁）；
     *  401 且不是登录请求本身 → 清登录态并提示先登录（顶部登录卡随之出现）。 */
    async j(url, opts) {
      const o = { ...(opts || {}) };
      const headers = { ...(o.headers || {}) };
      if (this.adminToken && !headers.Authorization) headers.Authorization = 'Bearer ' + this.adminToken;
      o.headers = headers;
      const r = await fetch(url, o);
      if (!r.ok) {
        if (r.status === 401 && url !== '/api/auth/login') {
          this.adminLogout();
          throw new Error('需要 admin 登录：请先用 admin 账号登录管理端');
        }
        let detail = '';
        try { detail = JSON.stringify(await r.json()).slice(0, 200); } catch (e) { /* 无 body 就算了 */ }
        throw new Error(`${url} → HTTP ${r.status} ${detail}`);
      }
      return r.json();
    },

    /** 右下 toast（4.5s 自动消失；kind: ''/ok/err）。 */
    toast(msg, kind) {
      this.toasts.push({ msg, kind: kind || '' });
      setTimeout(() => this.toasts.shift(), 4500);
    },

    /** 自定义确认框：返回 Promise<boolean>（比 window.confirm 好看且样式统一）。 */
    ask(text, danger) {
      return new Promise(resolve => { this.confirmState = { text, danger: !!danger, resolve }; });
    },

    switchTab(id) {
      this.tab = id;
      this.loadTab();
    },

    /** tab 首次进入/刷新时的数据加载分派。 */
    loadTab() {
      const loaders = {
        overview: this.loadOverview,
        decisions: this.loadDecisions,
        registry: this.loadRegistry,
        billing: this.loadBilling,
        presets: this.loadPresets,
        artifacts: this.loadArtifacts,
        debug: () => Promise.all([this.loadFault(), this.loadEvalRuns()]),
        users: () => this.adminMe ? this.loadUsers() : Promise.resolve(),  // 未登录不拉（拉了也是 401）
      };
      (loaders[this.tab] || (() => Promise.resolve()))()
        .catch(e => this.toast(String(e.message || e), 'err'));
    },

    // ---- ⓪ 总览：六路并发，谁挂了不拖累别人（allSettled，fail-loud 靠各页自查） ----
    async loadOverview() {
      const [dec, reg, exp, bill, usage, arts, evals] = await Promise.all([
        this.j('/api/decisions').catch(() => []),
        this.j('/api/registry').catch(() => []),
        this.j('/api/registry/exposed', { headers: { 'X-Contract-Version': '1' } }).catch(() => []),
        this.j('/api/billing/summary').catch(() => null),
        this.j('/api/billing/usage?limit=6').catch(() => []),
        this.j('/api/artifacts').catch(() => []),
        this.j('/api/eval/runs', { headers: { 'X-Contract-Version': '1' } }).catch(() => []),
      ]);
      this.decisions = dec; this.registry = reg; this.exposed = exp;
      this.billing = bill; this.usageRows = usage; this.artifacts = arts; this.evalRuns = evals;
    },

    // ---- ① 决策台账 ----
    async loadDecisions() { this.decisions = await this.j('/api/decisions'); },
    async decide(id, action) {
      // 拒绝是"否决 agent 的请求"，比批准更需要防手滑 → 弹确认；批准本身就是人工意图，直接执行
      if (action === 'reject') {
        const ok = await this.ask(`确认拒绝决策 ${id.slice(0, 13)}…？拒绝后 agent 将无法执行该操作（需重新发起申请）。`, true);
        if (!ok) return;
      }
      try {
        // 审批人由后端从 admin 令牌写入的登录名取（不再由前端/请求体自报）
        const r = await this.j(`/api/decisions/${id}/${action}`, { method: 'POST' });
        this.toast(`决策 ${id.slice(0, 8)}… → ${r.status === 'approved' ? '已批准，通行证已签发（600s 内有效，一次性）' : r.status}`,
                   action === 'approve' ? 'ok' : '');
        await this.loadDecisions();
      } catch (e) { this.toast(String(e.message || e), 'err'); }
    },
    async showToken(id) {
      // 通行证给人看一眼（正常链路里 token 由 engine 后端自取，永不进模型上下文）
      try {
        const r = await this.j(`/api/decisions/${id}/token`, { headers: { 'X-Contract-Version': '1' } });
        this.tokenModal = { id, token: r.token };
      } catch (e) { this.toast(String(e.message || e), 'err'); }
    },
    async copyToken() {
      try { await navigator.clipboard.writeText(this.tokenModal.token); this.toast('已复制到剪贴板', 'ok'); }
      catch (e) { this.toast('复制失败（浏览器限制），请手动选中', 'err'); }
    },
    statusClass(s) {
      return { pending: 'b-wait', approved: 'b-ok', used: 'b-mut', rejected: 'b-bad', expired: 'b-bad' }[s] || 'b-mut';
    },
    /** 状态中文化（原始枚举仍在 title 里可查，展示层给人话）。 */
    statusText(s) {
      return { pending: '待审批', approved: '已批准', used: '已核销', rejected: '已拒绝', expired: '已过期' }[s] || s;
    },

    // ---- ② 工具注册表 ----
    async loadRegistry() {
      this.registry = await this.j('/api/registry');
      this.exposed = await this.j('/api/registry/exposed', { headers: { 'X-Contract-Version': '1' } });
    },
    async toggle(r) {
      // 停用会让 agent 立刻失去这个工具（影响正在进行的对话）→ 确认框写明后果
      const ok = await this.ask(
        r.enabled
          ? `停用 ${r.tool_name}？模型工具面将立刻失去该工具（MCP list 变更推送 engine 重载），正在进行的对话会受影响。`
          : `启用 ${r.tool_name}？该工具将重新出现在模型工具面。`,
        r.enabled);
      if (!ok) return;
      try {
        await this.j(`/api/registry/${encodeURIComponent(r.tool_name)}/enabled`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ enabled: !r.enabled }),
        });
        this.toast(`${r.tool_name} → ${r.enabled ? '已停用' : '已启用'}（MCP 工具面已同步，engine 已推送重载）`, 'ok');
        await this.loadRegistry();
      } catch (e) { this.toast(String(e.message || e), 'err'); }
    },

    // ---- ③ 计费 ----
    async loadBilling() {
      this.billing = await this.j('/api/billing/summary');
      this.usageRows = await this.j('/api/billing/usage?limit=50');
    },
    /** 微元 → 元展示（1元=1e6微元；保留4位小数够演示精度）。 */
    yuan(micros) { return (Number(micros || 0) / 1e6).toFixed(4) + ' 元'; },

    // ---- ④ Presets ----
    async loadPresets() {
      const d = await this.j('/api/presets');
      this.presets = d.presets || d || [];   // platform 透传 engine 的 {"presets":[...]} 包装
      // 顺手刷新 name→中文 label 映射（计费/会话等页翻译用）
      this.presetMap = Object.fromEntries(this.presets.map(p => [p.name, p.label || p.name]));
    },
    /** 工具中文别名（无映射就原样返回，不硬猜）。 */
    toolZh(n) { return TOOL_ZH[n] || ''; },
    /** preset 中文 label（映射没加载完时回落英文标识，不显示空）。 */
    presetLabel(n) { return this.presetMap[n] || n; },
    /** 故障注入模式中文。 */
    faultModeZh(m) { return FAULT_ZH[m] || m; },

    // ---- ⑤ 交付物 ----
    async loadArtifacts() {
      const q = this.artifactGroup ? `?group=${encodeURIComponent(this.artifactGroup)}` : '';
      this.artifacts = await this.j('/api/artifacts' + q);
    },
    /** 管理员也走"取令牌→签名链接"两步（与用户端同一端点，四道闸不变）。 */
    async dlArtifact(id) {
      try {
        const d = await this.j(`/api/artifacts/${id}/download-token`, { method: 'POST' });
        window.open(d.download_url, '_blank');
      } catch (e) { this.toast('取下载链接失败：' + (e.message || e), 'err'); }
    },

    // ---- ⑥ 故障注入 + 评测 ----
    async loadFault() { this.fault = await this.j('/api/debug/fault'); },
    async setFault() {
      // 注入故障影响所有业务查询 → 非 NONE 必须确认；并提醒演示完恢复
      if (this.faultMode !== 'NONE') {
        const ok = await this.ask(
          `确认注入故障 ${this.faultMode}${this.faultMode === 'SLOW' ? `（慢 ${this.faultSlowMs}ms）` : ''}？` +
          '所有业务查询将受影响（熔断开→结构化错误）。演示完记得设回 NONE。', true);
        if (!ok) return;
      }
      try {
        await this.j('/api/debug/fault', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ mode: this.faultMode, slowMs: this.faultSlowMs }),
        });
        this.toast(`故障注入已设为 ${this.faultMode}`, this.faultMode === 'NONE' ? 'ok' : '');
        await this.loadFault();
      } catch (e) { this.toast(String(e.message || e), 'err'); }
    },
    async loadEvalRuns() {
      // 评测读接口也验契约头（EvalController 三个端点同款）
      this.evalRuns = await this.j('/api/eval/runs', { headers: { 'X-Contract-Version': '1' } });
    },
    /** metrics 是 jsonb::text；能解析就给人话通过率，解析不了返回 —（老 run 结构不同）。 */
    evalPass(r) {
      try {
        const m = JSON.parse(r.metrics);
        if (m.overall && typeof m.overall.pass_rate === 'number') {
          return (m.overall.pass_rate * 100).toFixed(1) + '%';
        }
        if (typeof m.hit_at_5 === 'number') return 'hit@5 ' + (m.hit_at_5 * 100).toFixed(0) + '%';  // G2 老结构
      } catch (e) { /* 不是 JSON 就原样展示 */ }
      return '—';
    },

    // ---- ⑦ 用户管理（裁决 m10281：管理端开户/停用；破坏性操作必须真 admin 令牌）----
    /** 带 admin 令牌的 fetch：401 自动退回登录卡（令牌过期/被清），其余错误抛给调用方 toast。 */
    async ja(url, opts) {
      const r = await fetch(url, { ...opts, headers: { ...(opts && opts.headers || {}), Authorization: 'Bearer ' + this.adminToken } });
      if (r.status === 401) { this.adminLogout(); throw new Error('admin 令牌已过期，请重新登录'); }
      if (!r.ok) {
        let detail = '';
        try { detail = (await r.json()).error || ''; } catch (e) { /* 无 body 就算了 */ }
        throw new Error(detail || `${url} → HTTP ${r.status}`);
      }
      return r.json();
    },
    /** 登录换 admin 令牌：非 admin 角色即使密码对也拒进（授权在角色，不在口令）。 */
    async adminLogin() {
      try {
        const r = await this.j('/api/auth/login', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ username: this.admLogin.username, password: this.admLogin.password }),
        });
        if (r.role !== 'admin') { this.toast(`账号 ${r.username} 不是管理员（role=${r.role}），用户管理需要 admin 角色`, 'err'); return; }
        this.adminToken = r.token;
        localStorage.setItem('opsintel_admin_token', r.token);
        this.adminMe = r;
        this.admLogin.password = '';
        this.toast(`已以 ${r.username}（管理员）登录管理端`, 'ok');
        await this.loadTab();
      } catch (e) { this.toast(String(e.message || e), 'err'); }
    },
    adminLogout() {
      this.adminToken = ''; this.adminMe = null; this.users = [];
      localStorage.removeItem('opsintel_admin_token');
    },
    async loadUsers() { this.users = await this.ja('/api/admin/users'); },
    /** 建账号：哈希在服务端生成（PasswordUtil，21万轮+随机盐），前端只发明文走本机 HTTP。 */
    async createUser() {
      if (!this.newU.username || !this.newU.userId || !this.newU.password) { this.toast('用户名 / 业务身份串 / 密码都要填', 'err'); return; }
      if (this.newU.password.length < 6) { this.toast('密码至少 6 位', 'err'); return; }
      this.creating = true;
      try {
        const r = await this.ja('/api/admin/users', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(this.newU),
        });
        this.toast(`账号 ${r.username}（${r.userId}，${r.role === 'admin' ? '管理员' : '普通用户'}）已创建，现在就能在门户登录`, 'ok');
        this.newU = { username: '', userId: '', password: '', role: 'user' };
        await this.loadUsers();
      } catch (e) { this.toast(String(e.message || e), 'err'); }
      finally { this.creating = false; }
    },
    /** 停用/恢复：停用即下次登录被拒（在线令牌 12h 内仍有效——无吊销是如实记录的边界）；不能停自己（服务端同款防自锁）。 */
    async toggleUser(u) {
      if (!u.disabled) {
        const ok = await this.ask(`停用账号 ${u.username}（${u.user_id}）？该账号将无法登录；历史数据（会话/文档/工单/计费）保留完好，可随时恢复。`, true);
        if (!ok) return;
      }
      try {
        await this.ja(`/api/admin/users/${encodeURIComponent(u.username)}/disabled`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ disabled: !u.disabled }),
        });
        this.toast(`${u.username} → ${u.disabled ? '已恢复，可正常登录' : '已停用，登录将被拒'}`, 'ok');
        await this.loadUsers();
      } catch (e) { this.toast(String(e.message || e), 'err'); }
    },
    /** 角色/状态中文化（表格里给人话，原值 title 备查）。 */
    roleZh(r) { return { user: '普通用户', admin: '管理员' }[r] || r; },

    /** 时间戳缩短显示（ISO → MM-DD HH:mm:ss）。 */
    short(ts) { return ts ? String(ts).replace('T', ' ').slice(5, 19) : '—'; },
    /** 相对时间（"3 分钟前"）：比裸时间戳更快建立直觉；超 48h 回落绝对时间。 */
    rel(ts) {
      if (!ts) return '—';
      const t = new Date(String(ts).replace(' ', 'T'));
      if (isNaN(t)) return this.short(ts);
      const s = Math.floor((Date.now() - t.getTime()) / 1000);
      if (s < 0 || s > 48 * 3600) return this.short(ts);
      if (s < 60) return '刚刚';
      if (s < 3600) return Math.floor(s / 60) + ' 分钟前';
      if (s < 86400) return Math.floor(s / 3600) + ' 小时前';
      return Math.floor(s / 86400) + ' 天前';
    },
  },

  mounted() {
    // 启动先拉一次 preset 映射：计费/总览等页的 preset 列要显示中文 label（m09518）；失败不吵
    this.j('/api/presets').then(d => {
      const list = d.presets || d || [];
      this.presetMap = Object.fromEntries(list.map(p => [p.name, p.label || p.name]));
    }).catch(() => {});
    // admin 令牌自检（与门户同款思路）：刷新页面后 localStorage 里的令牌可能已过期/被撤角色，
    // 先问 /api/auth/me 再决定是否已登录——通过/失败后再加载当前页签（全量上锁后未登录 401 很正常）
    if (this.adminToken) {
      this.j('/api/auth/me', { headers: { Authorization: 'Bearer ' + this.adminToken } })
        .then(me => {
          if (me.role === 'admin') this.adminMe = me;
          else this.adminLogout();   // 令牌还在但角色被改（数据库直改）→ 清掉重新登录
        })
        .catch(() => this.adminLogout())
        .finally(() => this.loadTab());
    } else {
      this.loadTab();
    }
    // 待批是时效性数据（通行证 600s 过期）→ 总览/台账页 15s 静默刷新；失败不吵（toast 只报一次会刷屏，静默吞）
    setInterval(() => {
      if (this.tab === 'overview') this.loadOverview().catch(() => {});
      else if (this.tab === 'decisions') this.loadDecisions().catch(() => {});
    }, 15000);
  },
}).mount('#app');
