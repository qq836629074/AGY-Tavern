import { ShelfView } from './views/ShelfView.js';
import { DiscoverView } from './views/DiscoverView.js';
import { ProfileView } from './views/ProfileView.js';
import { ReaderView } from './views/ReaderView.js';
import { TheaterView } from './views/TheaterView.js';
import { prefs, applyPrefsToDom } from './store/prefs_store.js';
import { lib, refreshShelf, goHome } from './store/library_store.js';

const { computed, onMounted, onBeforeUnmount } = window.Vue;

const App = {
  name: 'AgyMobileApp',
  components: {
    ShelfView,
    DiscoverView,
    ProfileView,
    ReaderView,
    TheaterView,
  },
  setup() {
    const activeRoute = computed(() => lib.activeRoute || 'shelf');
    const showBottomNav = computed(() =>
      activeRoute.value === 'shelf' ||
      activeRoute.value === 'discover' ||
      activeRoute.value === 'profile'
    );

    const navigate = (route) => {
      lib.activeRoute = route;
    };

    const updateKbOffset = () => {
      const vv = window.visualViewport;
      if (!vv) return;
      const offset = Math.max(0, window.innerHeight - vv.height - vv.offsetTop);
      document.documentElement.style.setProperty('--kb-offset', `${Math.round(offset)}px`);
    };

    let wakeLock = null;
    const requestWakeLock = async () => {
      if (navigator.wakeLock?.request && activeRoute.value === 'reader') {
        try {
          wakeLock = await navigator.wakeLock.request('screen');
        } catch (_) {}
      }
    };

    onMounted(() => {
      applyPrefsToDom();
      refreshShelf?.();
      updateKbOffset();
      window.visualViewport?.addEventListener('resize', updateKbOffset);
      window.visualViewport?.addEventListener('scroll', updateKbOffset);
      document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'visible') requestWakeLock();
      });
    });

    onBeforeUnmount(() => {
      window.visualViewport?.removeEventListener('resize', updateKbOffset);
      window.visualViewport?.removeEventListener('scroll', updateKbOffset);
      wakeLock?.release?.().catch?.(() => {});
    });

    return {
      prefs,
      lib,
      activeRoute,
      showBottomNav,
      navigate,
      goHome,
    };
  },
  template: `
    <div class="m-app-shell" :data-theme="prefs.theme">
      <main class="m-app-main" :class="{ 'with-bottom-nav': showBottomNav }">
        <ShelfView v-if="activeRoute === 'shelf'" />
        <DiscoverView v-else-if="activeRoute === 'discover'" />
        <ProfileView v-else-if="activeRoute === 'profile'" />
        <ReaderView v-else-if="activeRoute === 'reader'" />
        <TheaterView v-else-if="activeRoute === 'theater'" />
      </main>

      <nav v-if="showBottomNav" class="m-bottom-nav">
        <button :class="{ active: activeRoute === 'shelf' }" @click="navigate('shelf')">
          <span class="nav-icon">📚</span>
          <span class="nav-label">书架</span>
        </button>
        <button :class="{ active: activeRoute === 'discover' }" @click="navigate('discover')">
          <span class="nav-icon">🧭</span>
          <span class="nav-label">发现</span>
        </button>
        <button :class="{ active: activeRoute === 'profile' }" @click="navigate('profile')">
          <span class="nav-icon">👤</span>
          <span class="nav-label">我的</span>
        </button>
      </nav>

      <div v-if="lib.toastMsg" class="m-toast">{{ lib.toastMsg }}</div>
    </div>
  `,
};

if (window.Vue?.createApp) {
  window.Vue.createApp(App).mount('#app');
}
