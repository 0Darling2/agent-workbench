/**
 * OpsIntel 管理端逻辑（阶段 7 / G7，Vue 3 全局构建，零编译）。
 *
 * 设计：
 * - 与 API 同源（platform :8080 静态目录伺服），fetch 直接相对路径，无 CORS 配置。
 * - 每个 tab 惰性加载（switchTab 时才拉数据），错误统一进 this.error 顶部横幅（fail-loud 给人看）。
 * - 写操作（批准/拒绝/启停/故障注入）都是"人门"REST：管理权在人，不走 MCP（红线，同 RegistryController 取舍）。
 * - 评测 run 查询带 X-Contract-Version:1（契约②写路径同款要求，读路径 EvalController 也验）。
 */
const { createApp } = Vue;

createApp({
  data() {
    return {
      tabs: [
        { id: 'decisions', name: '决策台账' },
        { id: 'registry',  name: '工具注册表' },
        { id: 'billing',   name: '计费' },
        { id: 'presets',   name: 'Agent Presets' },
        { id: 'artifacts', name: '交付物' },
        { id: 'debug',     name: '故障注入 / 评测' },
      ],
      tab: 'decisions',
      // 各 tab 数据
      decisions: [], decidedBy: 'u_admin',
      registry: [], exposed: [],
      billing: null, usageRows: [],
      presets: [],
      artifacts: [], artifactGroup: '',
      fault: {}, faultMode: 'NONE', faultSlowMs: 2000,
      evalRuns: [],
      // 全局提示
      error: '', notice: '',
    };
  },

  methods: {
    /** 统一 fetch 包装：非 2xx 抛错（错误信息进顶部横幅），JSON 自动解析。 */
    async j(url, opts) {
      const r = await fetch(url, opts);
      if (!r.ok) {
        let detail = '';
        try { detail = JSON.stringify(await r.json()).slice(0, 200); } catch (e) { /* 无 body 就算了 */ }
        throw new Error(`${url} → HTTP ${r.status} ${detail}`);
      }
      return r.json();
    },

    switchTab(id) {
      this.tab = id;
      this.loadTab();
    },

    /** tab 首次进入/刷新时的数据加载分派。 */
    loadTab() {
      this.error = '';
      const loaders = {
        decisions: this.loadDecisions,
        registry: this.loadRegistry,
        billing: this.loadBilling,
        presets: this.loadPresets,
        artifacts: this.loadArtifacts,
        debug: () => Promise.all([this.loadFault(), this.loadEvalRuns()]),
      };
      (loaders[this.tab] || (() => Promise.resolve()))().catch(e => { this.error = String(e.message || e); });
    },

    // ---- ① 决策台账 ----
    async loadDecisions() { this.decisions = await this.j('/api/decisions'); },
    async decide(id, action) {
      try {
        const r = await this.j(`/api/decisions/${id}/${action}`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ decided_by: this.decidedBy }),
        });
        this.notice = `决策 ${id.slice(0, 8)}… → ${r.status}`;
        await this.loadDecisions();
      } catch (e) { this.error = String(e.message || e); }
    },
    async showToken(id) {
      // 通行证给人看一眼（正常链路里 token 由 engine 后端自取，永不进模型上下文）
      try {
        const r = await this.j(`/api/decisions/${id}/token`);
        this.notice = `通行证（一次性，绑工具+参数摘要+过期）：${r.token}`;
      } catch (e) { this.error = String(e.message || e); }
    },
    statusClass(s) {
      return { pending: 'b-wait', approved: 'b-ok', used: 'b-mut', rejected: 'b-bad', expired: 'b-bad' }[s] || 'b-mut';
    },

    // ---- ② 工具注册表 ----
    async loadRegistry() {
      this.registry = await this.j('/api/registry');
      this.exposed = await this.j('/api/registry/exposed');
    },
    async toggle(r) {
      try {
        await this.j(`/api/registry/${encodeURIComponent(r.tool_name)}/enabled`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ enabled: !r.enabled }),
        });
        this.notice = `${r.tool_name} → ${r.enabled ? '停用' : '启用'}（MCP 工具面已同步，engine 已推送重载）`;
        await this.loadRegistry();
      } catch (e) { this.error = String(e.message || e); }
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
    },

    // ---- ⑤ 交付物 ----
    async loadArtifacts() {
      const q = this.artifactGroup ? `?group=${encodeURIComponent(this.artifactGroup)}` : '';
      this.artifacts = await this.j('/api/artifacts' + q);
    },

    // ---- ⑥ 故障注入 + 评测 ----
    async loadFault() { this.fault = await this.j('/api/debug/fault'); },
    async setFault() {
      try {
        await this.j('/api/debug/fault', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ mode: this.faultMode, slowMs: this.faultSlowMs }),
        });
        this.notice = `故障注入已设为 ${this.faultMode}`;
        await this.loadFault();
      } catch (e) { this.error = String(e.message || e); }
    },
    async loadEvalRuns() {
      // 评测读接口也验契约头（EvalController 三个端点同款）
      this.evalRuns = await this.j('/api/eval/runs', { headers: { 'X-Contract-Version': '1' } });
    },

    /** 时间戳缩短显示（ISO → MM-DD HH:mm:ss）。 */
    short(ts) { return ts ? String(ts).replace('T', ' ').slice(5, 19) : '—'; },
  },

  mounted() { this.loadTab(); },
}).mount('#app');
