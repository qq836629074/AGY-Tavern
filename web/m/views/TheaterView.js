import { lib, showToast, goHome } from '../store/library_store.js';

const { ref, computed, nextTick, onBeforeUnmount } = window.Vue;

const renderBasicMarkdown = (text) => {
  let html = String(text || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
  html = html.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
  html = html.replace(/\*(.+?)\*/g, '<em>$1</em>');
  html = html.replace(/^---$/gm, '<hr />');
  html = html.replace(/\n/g, '<br />');
  return html;
};

export const TheaterView = {
  name: 'TheaterView',
  setup() {
    const streamContainerRef = ref(null);
    const inputText = ref('');
    const inputFocused = ref(false);
    const isComposing = ref(false);
    const streaming = ref(false);
    const textOnlyMode = ref(false);
    const statusDrawerOpen = ref(false);
    let abortCtrl = null;

    const theaterTitle = computed(() => lib.activeTheater?.title || '互动剧场');
    const messages = ref(
      Array.isArray(lib.activeTheater?.messages)
        ? [...lib.activeTheater.messages]
        : []
    );
    const floorCount = computed(() => messages.value.length);

    const scrollToBottom = () => {
      nextTick(() => {
        const el = streamContainerRef.value;
        if (el) el.scrollTop = el.scrollHeight;
      });
    };

    const stopStreaming = () => {
      if (abortCtrl) {
        abortCtrl.abort();
        abortCtrl = null;
      }
      streaming.value = false;
    };

    const sendAction = async (overrideText) => {
      const content = String(overrideText ?? inputText.value).trim();
      if (!content || streaming.value) return;

      const draft = content;
      inputText.value = '';
      messages.value.push({ id: `u_${Date.now()}`, role: 'user', content });
      const aiMsg = { id: `a_${Date.now()}`, role: 'assistant', content: '' };
      messages.value.push(aiMsg);
      scrollToBottom();

      streaming.value = true;
      abortCtrl = new AbortController();
      try {
        const res = await fetch('/api/llm/chat_stream', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          signal: abortCtrl.signal,
          body: JSON.stringify({
            theater_id: lib.activeTheater?.id || '',
            messages: messages.value.slice(0, -1).map((m) => ({ role: m.role, content: m.content })),
          }),
        });
        if (!res.ok || !res.body) {
          throw new Error(`请求失败 (${res.status})`);
        }
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split('\n');
          buffer = lines.pop() || '';
          for (const line of lines) {
            const trimmed = line.trim();
            if (!trimmed.startsWith('data:')) continue;
            const payload = trimmed.slice(5).trim();
            if (!payload || payload === '[DONE]') continue;
            try {
              const json = JSON.parse(payload);
              const delta = json.delta || json.content || json.text || '';
              if (delta) {
                aiMsg.content += delta;
                scrollToBottom();
              }
            } catch (_) {
              aiMsg.content += payload;
              scrollToBottom();
            }
          }
        }
      } catch (err) {
        if (err?.name !== 'AbortError') {
          messages.value.pop();
          inputText.value = draft;
          showToast(err?.message || '生成失败，已恢复草稿');
        }
      } finally {
        streaming.value = false;
        abortCtrl = null;
      }
    };

    const swipeLast = () => {
      if (streaming.value) return;
      const last = messages.value[messages.value.length - 1];
      const prevUser = messages.value[messages.value.length - 2];
      if (!last || last.role !== 'assistant' || !prevUser) return;
      messages.value.pop();
      const userText = prevUser.content;
      messages.value.pop();
      sendAction(userText);
    };

    const rewindLast = () => {
      if (streaming.value || !messages.value.length) return;
      const removed = messages.value.pop();
      if (removed?.role === 'user') {
        inputText.value = removed.content;
      }
      showToast('已撤回上一楼');
    };

    const handleKeydown = (e) => {
      if (e.key === 'Enter' && !e.shiftKey && !isComposing.value) {
        e.preventDefault();
        sendAction();
      }
    };

    onBeforeUnmount(() => {
      stopStreaming();
    });

    return {
      streamContainerRef,
      inputText,
      inputFocused,
      isComposing,
      streaming,
      textOnlyMode,
      statusDrawerOpen,
      theaterTitle,
      messages,
      floorCount,
      renderBasicMarkdown,
      sendAction,
      stopStreaming,
      swipeLast,
      rewindLast,
      handleKeydown,
      goHome,
    };
  },
  template: `
    <div class="theater-root">
      <header class="theater-topbar">
        <button class="btn-icon" @click="goHome">‹ 返回</button>
        <div class="theater-title-wrap">
          <div class="theater-title">{{ theaterTitle }}</div>
          <small>{{ floorCount }} 楼</small>
        </div>
        <div class="theater-actions">
          <button :class="{ active: textOnlyMode }" @click="textOnlyMode = !textOnlyMode">
            {{ textOnlyMode ? '摸鱼中' : '纯文字' }}
          </button>
          <button @click="statusDrawerOpen = !statusDrawerOpen">状态</button>
          <a href="/" class="btn-link">⚙️ 完整版</a>
        </div>
      </header>

      <main ref="streamContainerRef" class="theater-stream">
        <div
          v-for="(msg, idx) in messages"
          :key="msg.id || idx"
          class="theater-msg"
          :class="msg.role"
        >
          <div v-if="msg.role === 'user'" class="user-quote">{{ msg.content }}</div>
          <div v-else class="ai-prose">
            <img
              v-if="msg.image && !textOnlyMode"
              :src="msg.image"
              class="theater-illus"
            />
            <div v-html="renderBasicMarkdown(msg.content)"></div>
            <div v-if="idx === messages.length - 1 && !streaming" class="ai-msg-tools">
              <button @click="swipeLast">重写</button>
              <button @click="rewindLast">撤回</button>
            </div>
          </div>
        </div>
      </main>

      <div v-if="statusDrawerOpen" class="theater-status-drawer">
        <div class="drawer-head">
          <span>人物状态速览</span>
          <button @click="statusDrawerOpen = false">关闭</button>
        </div>
        <p class="empty-tip">当前楼层：{{ floorCount }}｜摸鱼模式：{{ textOnlyMode ? '开' : '关' }}</p>
      </div>

      <footer class="theater-input-bar" :class="{ expanded: inputFocused }">
        <textarea
          v-model="inputText"
          :rows="inputFocused ? 3 : 1"
          placeholder="输入你的行动…"
          @focus="inputFocused = true"
          @blur="inputFocused = !!inputText"
          @compositionstart="isComposing = true"
          @compositionend="isComposing = false"
          @keydown="handleKeydown"
        ></textarea>
        <button v-if="streaming" class="btn-stop" @click="stopStreaming">停止</button>
        <button v-else class="btn-send" @click="sendAction()">发送</button>
      </footer>
    </div>
  `,
};
