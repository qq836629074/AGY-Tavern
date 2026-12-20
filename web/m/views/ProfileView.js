import { toolsApi, aiSyncApi } from '../services/api_client.js';
import { prefsStore } from '../store/prefs_store.js';

const { defineComponent, ref, computed, onMounted } = window.Vue;

const THEME_OPTIONS = [
  { id: 'paper', name: '羊皮纸', color: '#f4ecd8' },
  { id: 'light', name: '纯白', color: '#ffffff' },
  { id: 'green', name: '护眼绿', color: '#cce8cf' },
  { id: 'sepia', name: '暖茶', color: '#e8dcc8' },
  { id: 'dark', name: '暗夜', color: '#1e1e1e' }
];

export default defineComponent({
  name: 'ProfileView',
  emits: ['toast'],
  setup(_, { emit }) {
    const prefs = prefsStore?.state || prefsStore || ref({
      pureReadingMode: false,
      hideIllustrations: false,
      theme: 'paper'
    });

    const stats = ref({ total_minutes: 0, total_words: 0, finished_chapters: 0 });

    // 底抽屉开关
    const activeDrawer = ref(''); // 'replace' | 'txt' | 'tts' | 'webdav'

    // 净化规则
    const replaceRules = ref([]);
    const newRuleName = ref('');
    const newRulePattern = ref('');
    const newRuleReplacement = ref('');
    const previewSample = ref('');
    const previewResult = ref('');

    // TXT 目录规则
    const txtRules = ref([]);
    const newTxtRuleName = ref('');
    const newTxtRuleRegex = ref('');

    // TTS 配置
    const ttsConfig = ref({
      engine: 'edge',
      voice: 'zh-CN-XiaoxiaoNeural',
      http_url: '',
      http_api_key: '',
      http_model: 'tts-1',
      circuit_open: false
    });

    // WebDAV 配置
    const webdavConfig = ref({
      url: '',
      username: '',
      password: ''
    });
    const syncing = ref(false);
    const syncReport = ref(null);

    const prefsObj = computed(() => (prefs?.value !== undefined ? prefs.value : prefs));

    function notify(msg, type = 'info') {
      emit('toast', { message: msg, type });
    }

    function persistPrefs() {
      if (prefsStore?.save) {
        prefsStore.save();
      } else {
        try {
          localStorage.setItem('agy_m_prefs', JSON.stringify(prefsObj.value));
        } catch {}
      }
    }

    function togglePureReadingMode() {
      prefsObj.value.pureReadingMode = !prefsObj.value.pureReadingMode;
      persistPrefs();
      notify(prefsObj.value.pureReadingMode ? '已开启纯享阅读模式' : '已关闭纯享阅读模式', 'info');
    }

    function toggleHideIllustrations() {
      prefsObj.value.hideIllustrations = !prefsObj.value.hideIllustrations;
      persistPrefs();
    }

    function selectTheme(themeId) {
      prefsObj.value.theme = themeId;
      persistPrefs();
      document.documentElement.setAttribute('data-theme', themeId);
    }

    async function fetchStats() {
      try {
        const r = await fetch('/api/reader/stats?days=30');
        const res = await r.json();
        stats.value = {
          total_minutes: res?.total_minutes ?? Math.round((res?.total_seconds || 0) / 60),
          total_words: res?.total_words ?? 0,
          finished_chapters: res?.finished_chapters ?? res?.chapters_read ?? 0
        };
      } catch {
        // 保持默认 0
      }
    }

    async function fetchReplaceRules() {
      try {
        const res = toolsApi?.listReplaceRules
          ? await toolsApi.listReplaceRules()
          : await (await fetch('/api/reader/replace_rules')).json();
        replaceRules.value = Array.isArray(res) ? res : (res?.rules || res?.data || []);
      } catch {
        replaceRules.value = [];
      }
    }

    async function addReplaceRule() {
      if (!newRulePattern.value.trim()) return;
      try {
        const payload = {
          name: newRuleName.value.trim() || newRulePattern.value.trim(),
          pattern: newRulePattern.value.trim(),
          replacement: newRuleReplacement.value,
          enabled: true
        };
        if (toolsApi?.saveReplaceRule) {
          await toolsApi.saveReplaceRule(payload);
        } else {
          await fetch('/api/reader/replace_rules', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
          });
        }
        newRuleName.value = '';
        newRulePattern.value = '';
        newRuleReplacement.value = '';
        notify('已添加净化规则', 'success');
        await fetchReplaceRules();
      } catch (err) {
        notify(`添加失败：${err.message || err}`, 'error');
      }
    }

    function runReplacePreview() {
      let text = previewSample.value;
      for (const r of replaceRules.value) {
        if (r.enabled === false || !r.pattern) continue;
        try {
          text = text.replace(new RegExp(r.pattern, 'g'), r.replacement || '');
        } catch {}
      }
      previewResult.value = text;
    }

    function exportReplaceRules() {
      window.open('/api/reader/replace_rules/export', '_blank', 'noopener');
    }

    async function fetchTxtRules() {
      try {
        const res = toolsApi?.listTxtRules
          ? await toolsApi.listTxtRules()
          : await (await fetch('/api/reader/txt_rules')).json();
        txtRules.value = Array.isArray(res) ? res : (res?.rules || res?.data || []);
      } catch {
        txtRules.value = [];
      }
    }

    async function addTxtRule() {
      if (!newTxtRuleName.value.trim() || !newTxtRuleRegex.value.trim()) return;
      try {
        const payload = { name: newTxtRuleName.value.trim(), rule: newTxtRuleRegex.value.trim() };
        if (toolsApi?.saveTxtRule) {
          await toolsApi.saveTxtRule(payload);
        } else {
          await fetch('/api/reader/txt_rules', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
          });
        }
        newTxtRuleName.value = '';
        newTxtRuleRegex.value = '';
        notify('已添加 TXT 目录规则', 'success');
        await fetchTxtRules();
      } catch (err) {
        notify(`保存失败：${err.message || err}`, 'error');
      }
    }

    async function deleteTxtRule(rule) {
      const id = rule.id || rule.name;
      try {
        await fetch(`/api/reader/txt_rules/${encodeURIComponent(id)}`, { method: 'DELETE' });
        txtRules.value = txtRules.value.filter((r) => (r.id || r.name) !== id);
        notify('已删除规则', 'success');
      } catch (err) {
        notify(`删除失败：${err.message || err}`, 'error');
      }
    }

    async function fetchTtsConfig() {
      try {
        const r = await fetch('/api/reader/tts/config');
        const res = await r.json();
        if (res && typeof res === 'object') Object.assign(ttsConfig.value, res);
      } catch {}
    }

    async function saveTtsConfig() {
      try {
        await fetch('/api/reader/tts/config', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(ttsConfig.value)
        });
        notify('已保存听书配置', 'success');
      } catch (err) {
        notify(`保存失败：${err.message || err}`, 'error');
      }
    }

    async function resetEdgeCircuit() {
      try {
        await fetch('/api/reader/tts/reset_circuit', { method: 'POST' });
        ttsConfig.value.circuit_open = false;
        notify('已重置 Edge 熔断状态', 'success');
      } catch (err) {
        notify(`重置失败：${err.message || err}`, 'error');
      }
    }

    async function saveWebdavConfig() {
      try {
        if (aiSyncApi?.saveWebdavConfig) {
          await aiSyncApi.saveWebdavConfig(webdavConfig.value);
        } else {
          await fetch('/api/reader/webdav/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(webdavConfig.value)
          });
        }
        notify('已保存 WebDAV 配置', 'success');
      } catch (err) {
        notify(`保存失败：${err.message || err}`, 'error');
      }
    }

    async function testWebdavConnection() {
      try {
        const r = await fetch('/api/reader/webdav/test', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(webdavConfig.value)
        });
        const res = await r.json();
        notify(res?.ok ? 'WebDAV 连接成功' : `连接失败：${res?.error || '未知错误'}`, res?.ok ? 'success' : 'error');
      } catch (err) {
        notify(`测试失败：${err.message || err}`, 'error');
      }
    }

    async function runWebdavSync() {
      if (syncing.value) return;
      syncing.value = true;
      syncReport.value = null;
      try {
        const r = await fetch('/api/reader/webdav/sync', { method: 'POST' });
        syncReport.value = await r.json();
        notify('双向同步完成', 'success');
      } catch (err) {
        syncReport.value = { error: String(err.message || err) };
        notify(`同步失败：${err.message || err}`, 'error');
      } finally {
        syncing.value = false;
      }
    }

    function openDrawer(name) {
      activeDrawer.value = name;
      if (name === 'replace') fetchReplaceRules();
      if (name === 'txt') fetchTxtRules();
      if (name === 'tts') fetchTtsConfig();
    }

    onMounted(() => {
      fetchStats();
    });

    return {
      THEME_OPTIONS,
      prefsObj,
      stats,
      activeDrawer,
      replaceRules,
      newRuleName,
      newRulePattern,
      newRuleReplacement,
      previewSample,
      previewResult,
      txtRules,
      newTxtRuleName,
      newTxtRuleRegex,
      ttsConfig,
      webdavConfig,
      syncing,
      syncReport,
      togglePureReadingMode,
      toggleHideIllustrations,
      selectTheme,
      openDrawer,
      addReplaceRule,
      runReplacePreview,
      exportReplaceRules,
      addTxtRule,
      deleteTxtRule,
      saveTtsConfig,
      resetEdgeCircuit,
      saveWebdavConfig,
      testWebdavConnection,
      runWebdavSync
    };
  },
  template: `
    <div class="m-view m-profile-view">
      <!-- 顶部阅读统计卡 -->
      <section class="m-stats-card">
        <div class="m-stat-item">
          <div class="m-stat-value">{{ stats.total_minutes }}</div>
          <div class="m-stat-label">近30日阅读(分)</div>
        </div>
        <div class="m-stat-item">
          <div class="m-stat-value">{{ stats.total_words }}</div>
          <div class="m-stat-label">总阅读字数</div>
        </div>
        <div class="m-stat-item">
          <div class="m-stat-value">{{ stats.finished_chapters }}</div>
          <div class="m-stat-label">读完章节</div>
        </div>
      </section>

      <!-- 核心设置开关区 -->
      <section class="m-card-group">
        <button type="button" class="m-list-action" @click="togglePureReadingMode">
          <span>🍃 纯享阅读模式</span>
          <span class="m-switch-pill" :class="{ on: prefsObj.pureReadingMode }">
            {{ prefsObj.pureReadingMode ? '已开启' : '已关闭' }}
          </span>
        </button>

        <button type="button" class="m-list-action" @click="toggleHideIllustrations">
          <span>隐藏插图（摸鱼模式）</span>
          <span class="m-switch-pill" :class="{ on: prefsObj.hideIllustrations }">
            {{ prefsObj.hideIllustrations ? '已开启' : '已关闭' }}
          </span>
        </button>

        <div class="m-theme-row">
          <span>快捷主题</span>
          <div class="m-theme-dots">
            <button
              v-for="t in THEME_OPTIONS"
              :key="t.id"
              type="button"
              class="m-theme-dot"
              :class="{ active: prefsObj.theme === t.id }"
              :style="{ background: t.color }"
              :title="t.name"
              @click="selectTheme(t.id)"
            ></button>
          </div>
        </div>
      </section>

      <!-- 工具箱入口卡片 -->
      <section class="m-card-group">
        <button type="button" class="m-list-action" @click="openDrawer('replace')">
          <span>净化规则管理</span>
          <span>›</span>
        </button>
        <button type="button" class="m-list-action" @click="openDrawer('txt')">
          <span>TXT 目录规则管理</span>
          <span>›</span>
        </button>
        <button type="button" class="m-list-action" @click="openDrawer('tts')">
          <span>听书与自定义 HttpTTS</span>
          <span>›</span>
        </button>
        <button type="button" class="m-list-action" @click="openDrawer('webdav')">
          <span>WebDAV 多端聚合同步</span>
          <span>›</span>
        </button>
      </section>

      <!-- 快捷入口 -->
      <section class="m-card-group">
        <a v-if="!prefsObj.pureReadingMode" href="/" class="m-list-action">
          <span>⚙️ 切回完整控制台（/）</span>
          <span>›</span>
        </a>
        <a href="/m/legacy" class="m-list-action">
          <span>📖 经典极简版（/m/legacy）</span>
          <span>›</span>
        </a>
      </section>

      <!-- 净化规则抽屉 -->
      <div v-if="activeDrawer === 'replace'" class="m-sheet-backdrop" @click.self="activeDrawer = ''">
        <div class="m-sheet-panel m-sheet-tall">
          <div class="m-sheet-header">
            <h3 class="m-sheet-title">净化规则管理</h3>
            <button type="button" class="m-icon-btn" @click="activeDrawer = ''">关闭</button>
          </div>
          <div class="m-inline-actions">
            <button type="button" class="m-btn m-btn-sm" @click="exportReplaceRules">导出 Legado JSON</button>
          </div>
          <div class="m-form-row">
            <input v-model="newRuleName" type="text" class="m-input" placeholder="规则名称" />
            <input v-model="newRulePattern" type="text" class="m-input" placeholder="正则匹配表达式" />
            <input v-model="newRuleReplacement" type="text" class="m-input" placeholder="替换为（留空即删除）" />
            <button type="button" class="m-btn m-btn-primary" @click="addReplaceRule">新增规则</button>
          </div>
          <div class="m-form-row">
            <input v-model="previewSample" type="text" class="m-input" placeholder="输入样本文本预览净化效果" />
            <button type="button" class="m-btn" @click="runReplacePreview">预览</button>
            <div v-if="previewResult" class="m-preview-box">{{ previewResult }}</div>
          </div>
          <div class="m-source-list">
            <div v-for="r in replaceRules" :key="r.id || r.name" class="m-source-row">
              <span>{{ r.name }}（{{ r.pattern }}）</span>
              <span>{{ r.enabled === false ? '停用' : '启用' }}</span>
            </div>
          </div>
        </div>
      </div>

      <!-- TXT 目录规则抽屉 -->
      <div v-if="activeDrawer === 'txt'" class="m-sheet-backdrop" @click.self="activeDrawer = ''">
        <div class="m-sheet-panel m-sheet-tall">
          <div class="m-sheet-header">
            <h3 class="m-sheet-title">TXT 目录规则管理</h3>
            <button type="button" class="m-icon-btn" @click="activeDrawer = ''">关闭</button>
          </div>
          <div class="m-form-row">
            <input v-model="newTxtRuleName" type="text" class="m-input" placeholder="规则名称" />
            <input v-model="newTxtRuleRegex" type="text" class="m-input" placeholder="章节标题正则" />
            <button type="button" class="m-btn m-btn-primary" @click="addTxtRule">导入自定义规则</button>
          </div>
          <div class="m-source-list">
            <div v-for="r in txtRules" :key="r.id || r.name" class="m-source-row">
              <div>
                <div>{{ r.name }}</div>
                <div class="m-source-url">{{ r.rule || r.pattern }}</div>
              </div>
              <button v-if="!r.builtin" type="button" class="m-btn m-btn-sm m-btn-danger" @click="deleteTxtRule(r)">删除</button>
            </div>
          </div>
        </div>
      </div>

      <!-- 听书与自定义 HttpTTS 抽屉 -->
      <div v-if="activeDrawer === 'tts'" class="m-sheet-backdrop" @click.self="activeDrawer = ''">
        <div class="m-sheet-panel m-sheet-tall">
          <div class="m-sheet-header">
            <h3 class="m-sheet-title">听书与自定义 HttpTTS</h3>
            <button type="button" class="m-icon-btn" @click="activeDrawer = ''">关闭</button>
          </div>
          <div class="m-form-row">
            <label class="m-label">默认引擎</label>
            <select v-model="ttsConfig.engine" class="m-select">
              <option value="edge">Edge TTS</option>
              <option value="http">自定义 HttpTTS / OpenAI</option>
              <option value="system">系统朗读</option>
            </select>
          </div>
          <div class="m-form-row">
            <label class="m-label">音色</label>
            <input v-model="ttsConfig.voice" type="text" class="m-input" placeholder="zh-CN-XiaoxiaoNeural" />
          </div>
          <div v-if="ttsConfig.engine === 'http'" class="m-form-row">
            <label class="m-label">HttpTTS / OpenAI 接口地址</label>
            <input v-model="ttsConfig.http_url" type="url" class="m-input" placeholder="https://api.openai.com/v1/audio/speech" />
            <input v-model="ttsConfig.http_api_key" type="password" class="m-input" placeholder="API Key（可选）" />
            <input v-model="ttsConfig.http_model" type="text" class="m-input" placeholder="model（如 tts-1）" />
          </div>
          <div class="m-inline-actions">
            <button type="button" class="m-btn m-btn-primary" @click="saveTtsConfig">保存配置</button>
            <button type="button" class="m-btn" @click="resetEdgeCircuit">
              重置 Edge 熔断（{{ ttsConfig.circuit_open ? '已熔断' : '正常' }}）
            </button>
          </div>
        </div>
      </div>

      <!-- WebDAV 同步抽屉 -->
      <div v-if="activeDrawer === 'webdav'" class="m-sheet-backdrop" @click.self="activeDrawer = ''">
        <div class="m-sheet-panel m-sheet-tall">
          <div class="m-sheet-header">
            <h3 class="m-sheet-title">WebDAV 多端聚合同步</h3>
            <button type="button" class="m-icon-btn" @click="activeDrawer = ''">关闭</button>
          </div>
          <div class="m-form-row">
            <label class="m-label">HTTPS 地址</label>
            <input v-model="webdavConfig.url" type="url" class="m-input" placeholder="https://dav.jianguoyun.com/dav/..." />
            <label class="m-label">账号</label>
            <input v-model="webdavConfig.username" type="text" class="m-input" placeholder="WebDAV 用户名" />
            <label class="m-label">密码 / 应用密码</label>
            <input v-model="webdavConfig.password" type="password" class="m-input" placeholder="WebDAV 密码" />
          </div>
          <div class="m-inline-actions">
            <button type="button" class="m-btn" @click="saveWebdavConfig">保存配置</button>
            <button type="button" class="m-btn" @click="testWebdavConnection">测试连接</button>
            <button type="button" class="m-btn m-btn-primary" :disabled="syncing" @click="runWebdavSync">
              {{ syncing ? '同步中…' : '☁️ 立即双向同步' }}
            </button>
          </div>
          <pre v-if="syncReport" class="m-debug-pre">{{ JSON.stringify(syncReport, null, 2) }}</pre>
        </div>
      </div>
    </div>
  `
});
