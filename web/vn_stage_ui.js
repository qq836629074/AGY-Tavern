/* AGY-Tavern Galgame Visual Novel Stage Engine (zero external dependencies) */
(function () {
  "use strict";

  var LS_MODE_KEY = "agy_tavern_stage_mode";
  var LS_ONLINE_KEY = "agy_tavern_vn_online_fetch";
  var LS_VOICE_KEY = "agy_tavern_vn_voice_mode";
  var LS_SPLIT_QUOTES_KEY = "agy_tavern_vn_split_quotes";

  var VN = {
    mode: localStorage.getItem(LS_MODE_KEY) === "vn" ? "vn" : "scroll",
    allowOnline: localStorage.getItem(LS_ONLINE_KEY) !== "0",
    splitQuotes: localStorage.getItem(LS_SPLIT_QUOTES_KEY) !== "0",
    voiceMode: (function () {
      var saved = localStorage.getItem(LS_VOICE_KEY) || "sfx";
      return (saved === "off" || saved === "neural" || saved === "sfx") ? saved : "sfx";
    })(), // sfx (Scheme A1 pack + B crisp SFX) | neural (Edge Online) | off
    sessionKey: "",
    turnKey: "",
    pages: [],
    pageIndex: 0,
    uiHidden: false,
    fullscreen: false,
    choicesHidden: false,
    choicesOpen: false,
    autoPlay: false,
    autoTimer: null,
    backlogOpen: false,
    bgActiveSlot: 0,
    lastLocation: "",
    lastAppliedBgUrl: "",
    sceneCache: {},      // location -> {url, category, source}
    sceneFetching: {},
    scenePickIndex: {},  // location -> next candidate offset
    lastSpeakers: [],    // up to 2 recent REAL onstage actors (never world cards)
    currentRoster: [],
    cutoutCache: {},     // rawUrl -> { url, isCutout, pending }
    touchState: {},      // actorKey -> { line, mood, zone, ts, streak, timer }
    typing: { active: false, timer: null, fullText: "", fullHtml: "", pos: 0, pageKey: "" },
    lastCueKey: "",
    lastCueTs: 0,
    lastSpokeActorKey: "",
    floorCgFloor: null,
    floorCgShowBg: true,
    floorCgIndex: 0,
  };

  function _esc(s) {
    if (typeof esc === "function") return esc(String(s == null ? "" : s));
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function _notify(msg) {
    if (typeof toast === "function") toast(msg);
  }

  function isVnStageMode() {
    return VN.mode === "vn";
  }

  function _stopAutoPlay() {
    VN.autoPlay = false;
    if (VN.autoTimer) {
      clearTimeout(VN.autoTimer);
      VN.autoTimer = null;
    }
  }

  function _syncMobileFullscreenOrientation(isFs) {
    try {
      if (window.AgyAndroid && typeof window.AgyAndroid.setFullscreenLandscape === "function") {
        window.AgyAndroid.setFullscreenLandscape(!!isFs);
        return;
      }
      if (window.screen && window.screen.orientation) {
        if (isFs && typeof window.screen.orientation.lock === "function") {
          window.screen.orientation.lock("landscape").catch(function () {});
        } else if (!isFs && typeof window.screen.orientation.unlock === "function") {
          window.screen.orientation.unlock();
        }
      }
    } catch (e) {}
  }

  function _exitNativeFullscreenIfNeeded() {
    try {
      if (document.fullscreenElement && document.exitFullscreen) {
        document.exitFullscreen().catch(function () {});
      }
    } catch (e) {}
  }

  function setStageDisplayMode(mode, opts) {
    var silent = Boolean(opts && opts.silent);
    var next = mode === "vn" ? "vn" : "scroll";
    if (VN.mode === next) return;
    var vbBefore = document.getElementById("viewBody");
    var sessNow = (typeof DATA !== "undefined" && DATA) ? DATA.active_session : (window.DATA && window.DATA.active_session);
    if (VN.mode === "scroll" && next === "vn" && vbBefore) {
      VN._savedScrollTop = vbBefore.scrollTop;
      VN._savedNearBottom = (vbBefore.scrollHeight - vbBefore.scrollTop - vbBefore.clientHeight) <= 120;
      VN._savedFloor = sessNow ? sessNow.current_floor : null;
    }
    VN.mode = next;
    if (document.body) document.body.classList.toggle("vn-active", next === "vn");
    try {
      localStorage.setItem(LS_MODE_KEY, next);
    } catch (e) {}
    _stopAutoPlay();
    if (next !== "vn" && window.ExtCenterUI && typeof window.ExtCenterUI.stopVoice === "function") {
      window.ExtCenterUI.stopVoice();
    }
    VN.uiHidden = false;
    if (next !== "vn" && VN.fullscreen) {
      VN.fullscreen = false;
      _syncMobileFullscreenOrientation(false);
      _exitNativeFullscreenIfNeeded();
    }
    if (typeof renderTopbar === "function") renderTopbar();
    if (typeof renderStage === "function") renderStage({ force: true });
    if (typeof renderActionDock === "function") renderActionDock();
    if (next === "scroll") {
      var curFloor = sessNow ? sessNow.current_floor : null;
      var shouldGoBottom = (VN._savedNearBottom !== false) || (VN._savedFloor !== null && curFloor !== VN._savedFloor);
      var restorePos = function () {
        var vbAfter = document.getElementById("viewBody");
        if (!vbAfter) return;
        if (shouldGoBottom) {
          vbAfter.scrollTop = vbAfter.scrollHeight;
        } else if (typeof VN._savedScrollTop === "number") {
          vbAfter.scrollTop = Math.min(VN._savedScrollTop, vbAfter.scrollHeight);
        }
      };
      requestAnimationFrame(function () {
        restorePos();
        setTimeout(restorePos, 45);
      });
    }
    if (!silent) {
      _notify(next === "vn" ? "🎮 已切换至「Galgame 视觉舞台模式」" : "📜 已切换回「小说卷轴模式」");
    }
  }

  function toggleStageDisplayMode() {
    setStageDisplayMode(VN.mode === "vn" ? "scroll" : "vn");
  }

  function isVnQuoteSplitMode() {
    return VN.splitQuotes !== false;
  }

  function setVnQuoteSplitMode(enabled) {
    var next = Boolean(enabled);
    if (VN.splitQuotes === next) return VN.splitQuotes;
    VN.splitQuotes = next;
    try {
      localStorage.setItem(LS_SPLIT_QUOTES_KEY, next ? "1" : "0");
    } catch (e) {}
    _stopAutoPlay();
    VN.turnKey = "";
    if (typeof renderStage === "function") renderStage({ force: true });
    _notify(next ? "💬 已切换为「按引号拆分台词页」模式" : "📄 已切换为「整段合并显示」模式");
    return VN.splitQuotes;
  }

  function toggleVnQuoteSplitMode() {
    return setVnQuoteSplitMode(!isVnQuoteSplitMode());
  }

  function _matchEmotionSlot(label) {
    var low = String(label || "").trim().toLowerCase();
    if (!low) return "normal";
    var map = [
      ["smug", /smug|grin|confident|tease|wink|得意|坏笑|自信|俏皮|挑眉|调侃|咧嘴/],
      ["shy", /shy|blush|embarrass|love|害羞|脸红|羞涩|娇羞|心动|腼腆/],
      ["angry", /angry|anger|mad|furious|annoy|生气|愤怒|恼怒|气愤|炸毛|鼓腮|怒/],
      ["sad", /sad|cry|tear|sorrow|depress|难过|伤心|悲伤|哭|委屈|低落|失落/],
      ["surprised", /surpris|shock|amaze|stun|惊讶|震惊|吃惊|惊愕|愣/],
      ["serious", /serious|stern|cold|focus|battle|严肃|认真|冷峻|凝重|警惕|冷静|思考/],
      ["happy", /happy|joy|smile|laugh|开心|高兴|微笑|笑|喜悦|愉悦|欢快/],
    ];
    for (var i = 0; i < map.length; i++) {
      if (map[i][1].test(low)) return map[i][0];
    }
    return "normal";
  }

  function _inferInlineMood(text, fallback) {
    var s = String(text || "");
    if (!s) return fallback || "normal";
    if (/脸红|耳根发烫|耳尖泛红|害羞|羞赧|低下头|移开视线|别开眼|支吾|唔……|不好意思|心跳加速|红了脸/.test(s)) return "shy";
    if (/怒道|冷哼|拍桌|咬牙|生气|瞪了|脸色不太好|沉下脸|冷下脸|皱紧眉头|不悦|住手|够了|闭嘴|放肆|可恶|喝道|质问|怒火/.test(s)) return "angry";
    if (/大惊|一愣|震惊|瞪大眼|倒吸|蹦起来|瞳孔骤缩|猛地抬头|？！|!\?|什么[？?！!]|竟然|居然|没想到|咦[？?！!]/.test(s)) return "surprised";
    if (/眼眶发红|低落|叹了口气|轻叹|委屈|泪|垂下眼|沉默片刻|惋惜|遗憾|无奈|苦笑|叹息|难过|抱歉|对不起/.test(s)) return "sad";
    if (/得意|挑眉|狡黠|坏笑|咧嘴|轻笑|勾起嘴角|哼哼|戏谑|调侃|玩味|颇有兴致|有趣|不错嘛/.test(s)) return "smug";
    if (/笑着|开心地|展颜|雀跃|笑起来|笑了一下|满意|微笑|柔和|笑意|太好了|欢迎|高兴|欣慰|开心|哈哈|诶嘿/.test(s)) return "happy";
    if (/冷静|严肃|沉声|凝重|警戒|警惕|汇报|确认|警告|必须|立刻|注意|任务|局势|冷静地|淡淡|面无表情|审视/.test(s)) return "serious";
    return fallback || "normal";
  }

  function _moodZhLabel(mood) {
    var map = {
      happy: "愉悦",
      shy: "微赧",
      angry: "愠怒",
      sad: "低落",
      surprised: "微惊",
      smug: "玩味",
      serious: "凝神",
    };
    return map[mood] || "";
  }

  function _detectTimePeriod(timeStr) {
    var t = String(timeStr || "");
    if (/深夜|午夜|子时|夜深|凌晨|夜里|夜晚|星夜|晚间|晚上|2[0-3]:|0[0-4]:|night|midnight/i.test(t)) return "night";
    if (/黄昏|傍晚|夕阳|日落|落日|薄暮|1[7-9]:|sunset|dusk/i.test(t)) return "sunset";
    if (/清晨|早晨|拂晓|黎明|破晓|早上|0[5-8]:|morning|dawn/i.test(t)) return "morning";
    return "day";
  }

  function _classifySceneCategory(loc) {
    var s = String(loc || "");
    if (/舰桥|飞船|太空|基地|指挥室|罗德岛|实验室|机库|核心塔/i.test(s)) return "scifi";
    if (/雪原|雪山|森林|树林|竹林|山谷|海边|沙滩|海岸|湖畔|郊外|公园/i.test(s)) return "nature";
    if (/宫殿|神殿|宗门|古堡|城墙|废墟|遗迹|祭坛|教堂|圣殿/i.test(s)) return "fantasy";
    if (/咖啡|茶室|教室|图书馆|书房|寝室|宿舍|卧室|房间|公寓|家中|客厅|酒店|老家|展厅|美术馆|办公室|画室|酒馆|酒吧|餐厅|室|馆|店|屋|房|厅/i.test(s)) return "indoor";
    return "urban";
  }

  function _buildProceduralSvg(category, period) {
    var palettes = {
      morning: ["#45598a", "#c98b9b", "#f3c79e"],
      day: ["#3a6ea5", "#76a9d6", "#d8e9f8"],
      sunset: ["#2b2147", "#9a4459", "#eb9561"],
      night: ["#0b1024", "#172042", "#283663"],
    };
    var pal = palettes[period] || palettes.night;
    var silColor = period === "day" ? "rgba(25,38,62,0.38)" : "rgba(10,14,28,0.68)";
    var accentGlow = period === "sunset" ? "rgba(255,196,120,0.28)" : period === "night" ? "rgba(130,170,255,0.22)" : "rgba(255,255,255,0.22)";
    var shapes = "";
    if (category === "indoor") {
      shapes =
        '<rect x="70" y="95" width="210" height="250" rx="6" fill="' + accentGlow + '"/>' +
        '<line x1="175" y1="95" x2="175" y2="345" stroke="' + silColor + '" stroke-width="6"/>' +
        '<line x1="70" y1="220" x2="280" y2="220" stroke="' + silColor + '" stroke-width="6"/>' +
        '<rect x="650" y="130" width="290" height="340" fill="' + silColor + '" opacity="0.55"/>' +
        '<rect x="0" y="420" width="1000" height="180" fill="' + silColor + '"/>';
    } else if (category === "nature") {
      shapes =
        '<path d="M0,430 Q180,290 360,390 T740,340 T1000,400 L1000,600 L0,600 Z" fill="' + silColor + '" opacity="0.5"/>' +
        '<path d="M0,470 Q240,380 480,450 T1000,430 L1000,600 L0,600 Z" fill="' + silColor + '"/>';
    } else if (category === "fantasy") {
      shapes =
        '<circle cx="770" cy="140" r="56" fill="' + accentGlow + '"/>' +
        '<path d="M0,460 L120,460 L145,270 L170,460 L260,460 L285,210 L315,460 L640,460 L680,190 L710,320 L740,250 L775,460 L1000,460 L1000,600 L0,600 Z" fill="' + silColor + '"/>';
    } else if (category === "scifi") {
      shapes =
        '<path d="M0,90 L160,150 L160,430 L0,490 Z M1000,90 L840,150 L840,430 L1000,490 Z" fill="' + silColor + '"/>' +
        '<line x1="160" y1="150" x2="840" y2="150" stroke="' + accentGlow + '" stroke-width="3"/>' +
        '<line x1="160" y1="430" x2="840" y2="430" stroke="' + accentGlow + '" stroke-width="3"/>';
    } else {
      shapes =
        '<path d="M0,450 L0,300 L70,300 L70,220 L145,220 L145,330 L220,330 L220,250 L310,250 L310,360 L430,360 L430,275 L520,275 L520,340 L630,340 L630,210 L725,210 L725,310 L820,310 L820,250 L920,250 L920,340 L1000,340 L1000,600 L0,600 Z" fill="' + silColor + '"/>';
    }
    return (
      '<svg class="vn-proc-svg" viewBox="0 0 1000 600" preserveAspectRatio="xMidYMid slice">' +
      '<defs><linearGradient id="vnSkyGrad" x1="0" y1="0" x2="0" y2="1">' +
      '<stop offset="0%" stop-color="' + pal[0] + '"/>' +
      '<stop offset="55%" stop-color="' + pal[1] + '"/>' +
      '<stop offset="100%" stop-color="' + pal[2] + '"/>' +
      '</linearGradient></defs><rect width="1000" height="600" fill="url(#vnSkyGrad)"/>' + shapes + "</svg>"
    );
  }

  var _GENERIC_GIVEN_STOP = /^(老师|母亲|父亲|妈妈|爸爸|主任|经理|会长|校长|小姐|先生|老板|医生|护士|学长|学姐|学弟|学妹|同学|教授|队长|警官|记者|导演|总监|助理|秘书|管家|大爷|大妈|老人|少女|少年)$/;

  function _collectActorRoster(sess) {
    var roster = [];
    if (!sess.is_world_card) {
      var primaryShort = String(sess.character_name || "").replace(/[🌏🌍🗺️✨📜🎭【】\[\]()（）].*$/g, "").split("·")[0].trim();
      roster.push({
        key: String(sess.character_id || ""),
        name: String(sess.character_name || "角色"),
        shortName: primaryShort,
        matchNames: primaryShort ? [primaryShort] : [],
        avatar: sess.character_avatar || null,
        sprites: sess.character_sprites || { slots: {}, has_alpha: false },
        isPrimary: true,
        isWorldCard: false,
      });
    }
    var ents = sess.entities || [];
    for (var i = 0; i < ents.length; i++) {
      var e = ents[i];
      if (!e || !e.name) continue;
      var ename = String(e.name).trim();
      var mNames = [ename];
      if (Array.isArray(e.aliases)) {
        for (var ai = 0; ai < e.aliases.length; ai++) {
          var al = String(e.aliases[ai] || "").trim();
          if (al.length >= 2 && al.length <= 6 && /^[\u4e00-\u9fa5A-Za-z0-9·]+$/.test(al) && mNames.indexOf(al) === -1) {
            mNames.push(al);
          }
        }
      }
      roster.push({
        key: String(e.effective_avatar_key || e.avatar_key || e.id || ""),
        name: ename,
        shortName: ename,
        matchNames: mNames,
        avatar: e.avatar || null,
        sprites: e.sprites || { slots: {}, has_alpha: false },
        isPrimary: false,
        isWorldCard: false,
        role: e.role || "",
        gender: e.gender || "",
        appearance: e.appearance || "",
        summary: e.summary || "",
        description: e.summary || e.appearance || "",
        personality: e.attitude || "",
        affection: typeof e.affection === "number" ? e.affection : null,
      });
    }
    // Add unambiguous 2-char Chinese given names (e.g. 林婉秋 -> 婉秋, 白小玉 -> 小玉) only when unique in roster
    var givenCounts = {};
    for (var g = 0; g < roster.length; g++) {
      var sn = roster[g].shortName || "";
      if (/^[\u4e00-\u9fa5]{3}$/.test(sn)) {
        var gv = sn.slice(1);
        if (!_GENERIC_GIVEN_STOP.test(gv)) {
          givenCounts[gv] = (givenCounts[gv] || 0) + 1;
        }
      }
    }
    for (var g2 = 0; g2 < roster.length; g2++) {
      var sn2 = roster[g2].shortName || "";
      if (/^[\u4e00-\u9fa5]{3}$/.test(sn2)) {
        var gv2 = sn2.slice(1);
        if (givenCounts[gv2] === 1 && roster[g2].matchNames.indexOf(gv2) === -1) {
          roster[g2].matchNames.push(gv2);
        }
      }
    }
    return roster;
  }

  window.__VN_INTERNAL = {
    VN: VN,
    _esc: _esc,
    _notify: _notify,
    _stopAutoPlay: _stopAutoPlay,
    _exitNativeFullscreenIfNeeded: _exitNativeFullscreenIfNeeded,
    _syncMobileFullscreenOrientation: _syncMobileFullscreenOrientation,
    _matchEmotionSlot: _matchEmotionSlot,
    _inferInlineMood: _inferInlineMood,
    _moodZhLabel: _moodZhLabel,
    _detectTimePeriod: _detectTimePeriod,
    _classifySceneCategory: _classifySceneCategory,
    _buildProceduralSvg: _buildProceduralSvg,
    _collectActorRoster: _collectActorRoster,
  };

  window.isVnStageMode = isVnStageMode;
  window.setStageDisplayMode = setStageDisplayMode;
  window.toggleStageDisplayMode = toggleStageDisplayMode;
  window.isVnQuoteSplitMode = isVnQuoteSplitMode;
  window.setVnQuoteSplitMode = setVnQuoteSplitMode;
  window.toggleVnQuoteSplitMode = toggleVnQuoteSplitMode;
})();

(function () {
  "use strict";
  var U = window.__VN_INTERNAL;
  if (!U) return;

  var NON_SPEAKER_PREFIX = /^(旁白|系统|提示|注|注意|备注|警告|总结|小结|结论|此时|此刻|随后|接着|然后|于是|突然|忽然|不久|片刻|良久|第二天|次日|傍晚|清晨|夜晚|中午|下午|上午|屏幕上|手机上|系统界面|公告|标题|时间|地点|场景|状态|心情|物品|剧情)$/;
  var CLAUSE_PREFIX_STOP_RE = /(?:顺着|心里|心底|心中|飞快|转了|看着|望着|听见|听到|觉得|想起|突然|忽然|脑海|手机|屏幕|话头|打趣|微微|轻轻|冷冷|悄悄|随即|于是|其实|可是|不过|但是|虽然|如果|因为|所以|甚至|居然|竟然|刚才|此刻|此时|随后|接着|然后|最后|终于|已经|正在|仿佛|好像|似乎|忍不住|不由得)/;
  var DIRECT_BAD_START_RE = /^[他她它你我这那一在把将被从向往到对跟和又也却便只才刚还就都可但虽因所随于]/;
  var VALID_ADHOC_ROLE_RE = /(?:^|[。！？!?\n，,；;\s])(?:坐在|站在|靠在)?(?:那位|这位|一位|旁边那位|左手边那位|右手边那位)?(?:白发苍苍的|戴眼镜的|年轻的|年长的|穿西装的)?(老编审|编审|评审|老板娘|服务员|工作人员|制片人|主持人|中年男人|中年女人|年轻女孩|老奶奶|老爷爷|老板|侍者|店员|医生|护士|保安|门卫|司机|前台|客服|导购|老师|教授|经理|主管|主任|院长|校长|局长|队长|警官|记者|评委|导演|编剧|助理|秘书|管家|掌柜|伙计|摊主|大爷|大妈|老人|老者|路人)(?:笑着|冷声|轻声|沉声|低声|点头|抬头|开口|连忙|急忙|忍不住|看到|摘下|揉了揉)?(?:[^。！？!?\n]{0,48})?(?:说道|问道|答道|回道|笑道|怒道|冷笑道|轻笑道|喊道|叹道|提醒道|解释道|催促道|补充道|开口|望向|看向|说|道|问|回)/;
  // Marks names acting as objects/targets/mentions rather than speaking subjects
  var OBJECT_PREPOSITION_RE = /(?:冲着?|对着?|向着?|朝着?|跟|与|和|同|给|把|被|替|帮|为|连同|背着|瞒着|陪着?|找|问|叫|喊|唤|称|提起?|提到|说起|说到|听人说|听说|想起|想到|念着|盯着|看着|望着|望向|看向|瞄向|瞥向|瞪着|迎着|顺着|揽着|抱着|搂着|拉着|拽着|牵着|扶着|推着|拍了?拍|摸了?摸|递给|塞给|搁到了?|放到了?|送到了?|发给|传给|落在|落回|停在|扫在|定格在|留在|在|让|令|使|请|约|见|遇|撞见|碰见|打量|审视|观察|模仿|误了|除了|关于|至于|包括|想起|像|比)[^，,。！？!?\n；;：:]{0,22}$/;
  // Explicit reveal phrases where the name after "是/竟是/发来" IS the speaker
  var REVEAL_SPEAKER_RE = /(?:竟是|正是|原来是|赫然是|分明是|居然是|竟然是|却是|就是|却是那位|发来的(?:微信|消息|短信|语音)|弹窗[—\-—\s]*是)[^，,。！？!?\n；;：:]{0,16}$/;
  // Unidentified voice intro cue ("一道清脆女声响起" -> wait for next paragraph to reveal speaker)
  var UNKNOWN_VOICE_CUE_RE = /(?:一道|一个|一阵|忽然|突然)[^，,。！？!?\n]{0,24}(?:女声|男声|嗓音|声音|声音响|响了起来|切了进来|插了进来|传了过来|传来)/;
  // Pronoun subject that refers back to ongoing scene actor (she/he) rather than protagonist
  var THIRD_PERSON_SUBJ_RE = /(?:^|[。！？!?\n，,；;——\s])(她|他)(?![们俩的])/;
  // Protagonist subject at clause start in narration (generalized, not limited to narrow verb whitelist)
  var PROTAGONIST_CLAUSE_RE = /(?:^|[。！？!?\n，,；;——\s])(你|我)(?![们俩的这那]|(?:口袋里|手机|兜里))/g;
  var TRIVIAL_TAG_RE = /^[\u4e00-\u9fa5A-Za-z0-9·]{0,8}(?:轻声|低声|冷声|沉声|柔声|笑着|冷笑着|淡淡|微微一笑|微微笑|叹气|叹了口气|回头|抬头|转头|开口|连忙|急忙|忍不住|终于|又|也|却|便|只)?(?:说道|问道|答道|回道|笑道|怒道|冷笑道|轻笑道|哼道|喊道|叫道|叹道|喃喃道|低语道|嘀咕道|补充道|打断道|接话道|催促道|回答道|解释道|说|道|问|答|回过去|回复|回|笑|哼|喊|叹|嘀咕|呢喃|嘟囔)\s*[:：，,]?\s*$/;
  var TRAILING_SAY_RE = /(?:，|,|\s)*(?:开口|索性|随口|顺口|轻声|低声|冷声|沉声|笑着|冷笑着|淡淡|忍不住)?(?:说道|问道|答道|回道|笑道|怒道|喊道|叹道|喃喃道|补充道|解释道|回答道|回过去|回复道|开口道|把话补完|接着说|补了一句|说|道|问|答|回)\s*[:：，,]?\s*$/;

  function _findActorByName(roster, nameHint) {
    var q = String(nameHint || "").trim();
    if (!q) return null;
    for (var i = 0; i < roster.length; i++) {
      if (roster[i].name === q || roster[i].shortName === q) return roster[i];
      var mns = roster[i].matchNames || [];
      if (mns.indexOf(q) >= 0) return roster[i];
    }
    for (var j = 0; j < roster.length; j++) {
      var n = roster[j].shortName || roster[j].name;
      if (n && n.length >= 2 && (q.indexOf(n) >= 0 || (q.length >= 2 && n.indexOf(q) >= 0))) return roster[j];
    }
    return null;
  }

  function _speakerKeyOf(sp) {
    if (!sp) return "";
    if (sp.isProtagonist) return "__PROTAGONIST__";
    if (sp.actor && sp.actor.key) return "actor:" + sp.actor.key;
    return "label:" + String(sp.label || "");
  }

  function _clauseBeforePos(text, pos) {
    var sub = text.slice(0, pos);
    var m = sub.match(/[^。！？!?\n，,；;：:——]*$/);
    return m ? m[0] : sub;
  }

  function _isNameInObjectPosition(text, pos) {
    var clause = _clauseBeforePos(text, pos);
    if (!clause) return false;
    if (REVEAL_SPEAKER_RE.test(clause)) return false;
    // Also check "是XXX发来的微信" pattern
    if (/是\s*$/.test(clause) && /^.{1,8}发来/.test(text.slice(pos))) return false;
    // Locative modifier before subject head: "坐在她身旁的白小玉", "站在门口的罗妍", "主位上的冯国安"
    if (/(?:坐在|站在|靠在|立在|倚在|走在|停在|主位上|左手边|右手边)[^，,。！？!?\n]{0,12}的\s*$/.test(clause)) return false;
    return OBJECT_PREPOSITION_RE.test(clause);
  }

  function _findSubjectSpeakerInText(text, roster, personaName, opts) {
    opts = opts || {};
    var s = String(text || "");
    if (!s.trim()) return null;
    var preferFirst = !!opts.preferFirst;
    var candidates = [];

    function pushMatches(nameStr, spObj) {
      if (!nameStr || nameStr.length < 2) return;
      var idx = 0;
      while (idx < s.length) {
        var pos = s.indexOf(nameStr, idx);
        if (pos < 0) break;
        idx = pos + nameStr.length;
        var clause = _clauseBeforePos(s, pos);
        var isReveal = REVEAL_SPEAKER_RE.test(clause) || (/是\s*$/.test(clause) && /^.{1,8}发来/.test(s.slice(pos)));
        var isObj = !isReveal && _isNameInObjectPosition(s, pos);
        if (isObj) continue;
        // Skip names embedded as mere possessives inside someone else's object phrase, or passive mention "XXX的会"
        var after = s.slice(pos + nameStr.length, pos + nameStr.length + 4);
        if (/^的(?:会|事|话|电话|微信|手机|名)/.test(after) && !/^\s*$/.test(clause)) continue;
        candidates.push({
          pos: pos,
          len: nameStr.length,
          reveal: isReveal,
          sp: spObj,
        });
      }
    }

    for (var i = 0; i < roster.length; i++) {
      var a = roster[i];
      var names = (a.matchNames && a.matchNames.length) ? a.matchNames : [a.shortName || a.name];
      var spA = { actor: a, label: a.shortName || a.name, isProtagonist: false };
      for (var ni = 0; ni < names.length; ni++) {
        pushMatches(String(names[ni] || "").trim(), spA);
      }
    }

    if (personaName && personaName.length >= 2) {
      pushMatches(personaName, { actor: null, label: personaName, isProtagonist: true });
    }

    // Second/first-person protagonist as clause subject in narration (e.g. "你支着身子", "你压根没经过大脑思考")
    PROTAGONIST_CLAUSE_RE.lastIndex = 0;
    var pm;
    while ((pm = PROTAGONIST_CLAUSE_RE.exec(s)) !== null) {
      var pPos = pm.index + (pm[0].length - pm[1].length);
      var pAfter = s.slice(pPos + 1, pPos + 6);
      if (/^(?:自己)?(?:这|那|个|位|句|声|眼|边|旁|身|手|脸|肩|怀|心口|锁骨|小腿|袖口|夹克|藏青)/.test(pAfter)) continue;
      if (_isNameInObjectPosition(s, pPos)) continue;
      candidates.push({
        pos: pPos,
        len: 1,
        reveal: false,
        sp: { actor: null, label: personaName || "你", isProtagonist: true },
      });
    }

    if (!candidates.length) return null;

    // Prefer explicit reveal phrases (e.g. "竟是...罗妍", "是林婉秋发来的微信") when present
    var reveals = candidates.filter(function (c) { return c.reveal; });
    var pool = reveals.length ? reveals : candidates;
    pool.sort(function (a, b) {
      if (preferFirst) {
        if (a.pos !== b.pos) return a.pos - b.pos;
        return b.len - a.len;
      }
      if (a.pos !== b.pos) return b.pos - a.pos;
      return b.len - a.len;
    });
    var win = pool[0];
    return {
      actor: win.sp.actor,
      label: win.sp.label,
      isProtagonist: !!win.sp.isProtagonist,
      _pos: win.pos,
    };
  }

  function _detectSelfIntroInQuote(quoteInner, roster, personaName) {
    var q = String(quoteInner || "").trim();
    if (!q) return null;
    // "我是...梁雪娴" / "我叫XXX" / "我林婉秋什么时候怕过"
    for (var i = 0; i < roster.length; i++) {
      var a = roster[i];
      var names = (a.matchNames && a.matchNames.length) ? a.matchNames : [a.shortName || a.name];
      for (var ni = 0; ni < names.length; ni++) {
        var n = String(names[ni] || "").trim();
        if (!n || n.length < 2) continue;
        var pos = q.indexOf(n);
        if (pos < 0) continue;
        var before = q.slice(Math.max(0, pos - 20), pos);
        if (/(?:我是|我叫|我就是|本人叫|本人是)[^，,。！？!?]{0,14}$/.test(before) || /(?:^|[，,。！？!?\s])我$/.test(before)) {
          return { actor: a, label: a.shortName || a.name, isProtagonist: false };
        }
      }
    }
    if (personaName && personaName.length >= 2) {
      var ppos = q.indexOf(personaName);
      if (ppos >= 0) {
        var pb = q.slice(Math.max(0, ppos - 16), ppos);
        if (/(?:我是|我叫|我就是)[^，,。！？!?]{0,12}$/.test(pb) || /(?:^|[，,。！？!?\s])我$/.test(pb)) {
          return { actor: null, label: personaName, isProtagonist: true };
        }
      }
    }
    return null;
  }

  function _detectAddresseeInQuote(quoteInner, roster, personaName) {
    // Detects who the speaker is directly addressing at the opening of the quote (so they CANNOT be the speaker!)
    var q = String(quoteInner || "").replace(/^[…\.\s]+/, "").trim();
    if (!q) return null;
    var head = q.slice(0, 18);
    // Strip harmless interjections before vocative: "行了，梁大记者" / "对了，学弟" / "秋、秋远学弟"
    var normHead = head.replace(/^([\u4e00-\u9fa5])、\1/, "$1").replace(/^(?:行了|好了|好啦|喂|嗨|对了|说起来|再说了|老实交代|其实|不过|等等|哎|诶)[，,！!、\s]*/, "");
    var targets = [];
    for (var i = 0; i < roster.length; i++) {
      var a = roster[i];
      var names = (a.matchNames && a.matchNames.length) ? a.matchNames : [a.shortName || a.name];
      for (var ni = 0; ni < names.length; ni++) {
        var n = String(names[ni] || "").trim();
        if (!n || n.length < 2) continue;
        if (normHead.indexOf(n) === 0) {
          var after = normHead.slice(n.length);
          if (/^(?:[，,！!？?…\s]|姐|哥|总|学姐|学弟|学长|学妹|主任|老师|经理|大记者|记者|小姐|先生|觉得|你|这)/.test(after)) {
            targets.push({ len: n.length, sp: { actor: a, label: a.shortName || a.name, isProtagonist: false } });
          }
        }
      }
    }
    if (personaName && personaName.length >= 2 && normHead.indexOf(personaName) === 0) {
      var pafter = normHead.slice(personaName.length);
      if (/^(?:[，,！!？?…\s]|学弟|学长|小友|小学弟|大编剧|编剧|你|这)/.test(pafter)) {
        targets.push({ len: personaName.length, sp: { actor: null, label: personaName, isProtagonist: true } });
      }
    }
    // Also detect surname+title vocative like "林总觉得呢" / "梁大记者" -> map to unique matching surname in roster
    if (!targets.length) {
      var surM = normHead.match(/^([\u4e00-\u9fa5])(?:总|大记者|记者|主任|老师|学姐|学弟|小友)(?:[，,！!？?…\s]|觉得|自己|你)/);
      if (surM) {
        var sur = surM[1];
        if (personaName && personaName.charAt(0) === sur && /小友|学弟|大编剧/.test(surM[0])) {
          return { actor: null, label: personaName, isProtagonist: true };
        }
        var surHits = roster.filter(function (r) { return (r.shortName || "").charAt(0) === sur; });
        if (surHits.length === 1) {
          return { actor: surHits[0], label: surHits[0].shortName || surHits[0].name, isProtagonist: false };
        }
      }
    }
    if (!targets.length) return null;
    targets.sort(function (a, b) { return b.len - a.len; });
    return targets[0].sp;
  }

  function _findLastMentionedInText(text, roster, personaName) {
    return _findSubjectSpeakerInText(text, roster, personaName, { preferFirst: false });
  }

  function _inferAdhocNameFromClause(clause) {
    var s = String(clause || "").replace(/[。！？!?\s]+$/, "").trim();
    if (!s) return "";
    // Strict whitelist of common passerby/role titles directly performing a speech verb — NEVER guess arbitrary substrings!
    var m = s.match(VALID_ADHOC_ROLE_RE);
    return m ? m[1] : "";
  }

  function _scanSpeechQuotes(line) {
    var pairs = { "“": "”", "「": "」", "『": "』" };
    var segs = [];
    var buf = "";
    var i = 0;
    while (i < line.length) {
      var ch = line[i];
      var closeCh = pairs[ch];
      if (closeCh) {
        var end = line.indexOf(closeCh, i + 1);
        if (end > i + 1) {
          var inner = line.slice(i + 1, end);
          var prevChar = i > 0 ? line[i - 1] : "";
          var nextChunk = line.slice(end + 1, end + 6);
          var precededByIntro = i === 0 || /[:：，,\s。！？]/.test(prevChar);
          var hasSentenceEnd = /[。！？!?…~～]$/.test(inner.trim());
          // Handle split dialogue like: “我左手可好着呢，”你支着身子...
          var isSplitLeadQuote = i === 0 && /[，,]$/.test(inner.trim()) && inner.trim().length >= 3;
          var looksLikeInlineTerm =
            !isSplitLeadQuote && (
              (inner.length <= 10 && !hasSentenceEnd && !/[:：]$/.test(buf.trim())) ||
              /^(?:的|门面|二字|两字|两个字|一词|那句|这句|这几个字|店|铺|社|馆)/.test(nextChunk) ||
              /(?:那句|这句|叫|名为|写着|标着|问|套|所谓)$/.test(buf.trim())
            );

          if ((precededByIntro || hasSentenceEnd || isSplitLeadQuote) && !looksLikeInlineTerm && inner.trim().length >= 1) {
            if (buf) {
              segs.push({ type: "narr", text: buf });
              buf = "";
            }
            segs.push({ type: "quote", open: ch, close: closeCh, text: ch + inner.trim() + closeCh, inner: inner.trim() });
            i = end + 1;
            continue;
          }
        }
      }
      buf += ch;
      i += 1;
    }
    if (buf) segs.push({ type: "narr", text: buf });
    return segs;
  }

  function _stripDanglingMdStars(text) {
    var s = String(text || "").trim();
    if (!s) return s;
    // Strip unbalanced leading/trailing single * left over when italic narration is sliced across dialogue quotes
    var singleStars = s.replace(/\*\*/g, "").match(/\*/g);
    if (singleStars && singleStars.length % 2 === 1) {
      s = s.replace(/^\*(?!\*)\s*/, "").replace(/\s*(?<!\*)\*$/, "");
    }
    return s;
  }

  function _cleanNarrationBeat(raw) {
    var s = _stripDanglingMdStars(raw);
    if (!s) return "";
    if (TRIVIAL_TAG_RE.test(s)) return "";
    s = s.replace(TRAILING_SAY_RE, "").replace(/[:：，,]+$/, "").trim();
    if (!s || s.length <= 1) return "";
    if (!/[。！？!?…—”」』]$/.test(s)) s += "。";
    return s;
  }

  function _parseTurnIntoPages(sess, rawText, defaultMood) {
    var roster = U._collectActorRoster(sess);
    U.VN.currentRoster = roster;
    var personaName = String(sess.persona_name || "").replace(/[【】\[\]()（）·].*$/g, "").trim();

    var cleaned = String(rawText || "")
      .replace(/<tavern_meta>[\s\S]*?(<\/tavern_meta>|$)/gi, "")
      .replace(/```[\s\S]*?```/g, "")
      .trim();

    if (!cleaned) {
      return [{ kind: "narration", speaker: null, speakerLabel: "旁白", mood: "normal", text: "（剧情静候展开…）" }];
    }

    var rawLines = cleaned.split(/\n+/).map(function (p) { return p.trim(); }).filter(Boolean);
    var pages = [];
    var curMood = U._matchEmotionSlot(defaultMood);
    var inSystemBlock = false;
    var spriteTagRe = /[〈<]\s*(?:立绘|表情|sprite)\s*[:：]\s*([^〉>]+)[〉>]/gi;
    var paraEntries = [];

    // Pass 1: segment paragraphs into narration / system / dialogue pages with local attribution hints
    for (var li = 0; li < rawLines.length; li++) {
      var line = rawLines[li];
      var pEntry = { start: pages.length, text: "" };
      paraEntries.push(pEntry);
      var tagSpeaker = null;
      line = line.replace(spriteTagRe, function (_all, inner) {
        var parts = String(inner || "").split(/[:：|]/).map(function (x) { return x.trim(); }).filter(Boolean);
        if (parts.length >= 2) {
          var found = _findActorByName(roster, parts[0]);
          if (found) tagSpeaker = { actor: found, label: found.shortName || found.name, isProtagonist: false };
          curMood = U._matchEmotionSlot(parts[1]);
        } else if (parts.length === 1) {
          curMood = U._matchEmotionSlot(parts[0]);
        }
        return "";
      }).trim();
      pEntry.text = line;
      if (!line) continue;

      // Detect system notification intro or lines
      if (/^系统(?:界面|提示|通知|消息)?.*[:：]?$/.test(line) && line.length <= 24) {
        inSystemBlock = true;
        pages.push({ kind: "narration", speaker: null, speakerLabel: "旁白", mood: "normal", text: line.replace(/[:：]+$/, "。"), _raw: line });
        continue;
      }
      if (inSystemBlock && /^[「『【\[].+[」』】\]]$/.test(line)) {
        pages.push({ kind: "system", speaker: null, speakerLabel: "系统提示", mood: "normal", text: line });
        continue;
      }
      inSystemBlock = false;

      // 1) Direct script line: "任盈：「听说陈会长亲自约你了？」" or "阿米娅：准备好了吗？"
      var directM = line.match(/^([^\s「『“"：:，。！？*_`#>0-9]{1,8})\s*[:：]\s*(.+)$/);
      if (directM && !NON_SPEAKER_PREFIX.test(directM[1]) && !CLAUSE_PREFIX_STOP_RE.test(directM[1])) {
        var prefixWho = directM[1].trim();
        var spoken = directM[2].trim();
        var matchedActor = _findActorByName(roster, prefixWho);
        var isPro = !matchedActor && (
          prefixWho === "你" ||
          prefixWho === "我" ||
          (personaName && (prefixWho === personaName || (prefixWho.length >= 2 && personaName.indexOf(prefixWho) >= 0)))
        );
        var looksLikeShortName =
          prefixWho.length >= 2 &&
          prefixWho.length <= 5 &&
          /^[\u4e00-\u9fa5A-Za-z·]+$/.test(prefixWho) &&
          !DIRECT_BAD_START_RE.test(prefixWho);
        var spokenIsQuoted = /^[“「『"]/.test(spoken);
        if (matchedActor || isPro || (looksLikeShortName && spokenIsQuoted)) {
          var spObj = matchedActor
            ? { actor: matchedActor, label: matchedActor.shortName || matchedActor.name, isProtagonist: false }
            : { actor: null, label: isPro ? (personaName || prefixWho) : prefixWho, isProtagonist: !!isPro };
          pages.push({
            kind: "dialogue",
            speaker: spObj.actor,
            speakerLabel: spObj.label,
            isProtagonist: spObj.isProtagonist,
            mood: U._inferInlineMood(spoken, curMood),
            text: spoken,
            _locked: spObj,
          });
          continue;
        }
      }

      // 2) Scan for embedded spoken dialogue vs narration
      var segs = _scanSpeechQuotes(line);
      var hasQuote = segs.some(function (x) { return x.type === "quote"; });
      if (!hasQuote) {
        pages.push({
          kind: "narration",
          speaker: null,
          speakerLabel: "旁白",
          mood: U._inferInlineMood(line, curMood),
          text: _stripDanglingMdStars(line),
          _raw: line,
        });
        continue;
      }

      var inlineSp = tagSpeaker;
      var inlineAdhoc = null;
      var inlineUnknownVoice = false;
      var inlineThirdPronoun = false;
      var prevNarrWasSystemCue = false;
      for (var si = 0; si < segs.length; si++) {
        var seg = segs[si];
        if (seg.type === "narr") {
          prevNarrWasSystemCue = /(?:提示音|系统提示|系统通知|脑海里.{0,8}响起)/.test(seg.text);
          inlineUnknownVoice = UNKNOWN_VOICE_CUE_RE.test(seg.text);
          inlineThirdPronoun = THIRD_PERSON_SUBJ_RE.test(seg.text);
          var hit = inlineUnknownVoice ? null : _findSubjectSpeakerInText(seg.text, roster, personaName, { preferFirst: false });
          if (hit) {
            inlineSp = hit;
            inlineAdhoc = null;
          } else {
            var adhoc = _inferAdhocNameFromClause(seg.text);
            if (adhoc) inlineAdhoc = { actor: null, label: adhoc, isProtagonist: false };
          }
          var beatMood = U._inferInlineMood(seg.text, curMood);
          var cleanNarr = _cleanNarrationBeat(seg.text);
          if (cleanNarr) {
            pages.push({ kind: "narration", speaker: null, speakerLabel: "旁白", mood: beatMood, text: cleanNarr, _raw: seg.text });
          }
          curMood = beatMood;
        } else {
          if (prevNarrWasSystemCue || /^[「『【]?(?:您收到了|获得|系统提示|任务完成|解锁)/.test(seg.inner || "")) {
            prevNarrWasSystemCue = false;
            pages.push({ kind: "system", speaker: null, speakerLabel: "系统提示", mood: "normal", text: seg.text });
            continue;
          }
          // Same-line post-quote narration attribution (e.g. “我左手可好着呢，”你支着身子...)
          var inlinePostSp = null;
          var inlinePostAdhoc = null;
          if (!inlineSp && si + 1 < segs.length && segs[si + 1].type === "narr") {
            inlinePostSp = _findSubjectSpeakerInText(segs[si + 1].text, roster, personaName, { preferFirst: true });
            if (!inlinePostSp) {
              var peekAdhoc = _inferAdhocNameFromClause(segs[si + 1].text);
              if (peekAdhoc) inlinePostAdhoc = { actor: null, label: peekAdhoc, isProtagonist: false };
            }
          }
          pages.push({
            kind: "dialogue",
            speaker: null,
            speakerLabel: "对话",
            isProtagonist: false,
            mood: U._inferInlineMood(seg.text, curMood),
            text: seg.text,
            _inner: seg.inner || "",
            _inlinePre: inlineSp,
            _inlinePost: inlinePostSp,
            _inlineAdhoc: inlineAdhoc || inlinePostAdhoc,
            _unknownVoice: inlineUnknownVoice,
            _thirdPronoun: inlineThirdPronoun,
            _hasInlinePreNarr: si > 0 && segs[si - 1].type === "narr",
          });
          // Reset single-use inline cue after consuming a quote
          inlineUnknownVoice = false;
          inlineThirdPronoun = false;
        }
      }
    }

    // Pass 2: cross-paragraph attribution with subject/object filtering, lookahead & vocative exclusion
    var defaultSingleSp = (!sess.is_world_card && roster[0])
      ? { actor: roster[0], label: roster[0].shortName || roster[0].name, isProtagonist: false }
      : null;
    var lastSpeaker = defaultSingleSp;
    var activeNonPro = defaultSingleSp;
    var protagonistSp = { actor: null, label: personaName || "你", isProtagonist: true };

    function _conflictsWithAddressee(cand, addressee) {
      if (!cand || !addressee) return false;
      var ck = _speakerKeyOf(cand);
      var ak = _speakerKeyOf(addressee);
      return !!(ck && ak && ck === ak);
    }

    function _peekNextNarrAttribution(startIdx, addressee, requireNonPro, deepReveal) {
      // Inspect immediately following narration pages before the next dialogue (or deeper if unknownVoice)
      var limit = deepReveal ? Math.min(pages.length, startIdx + 7) : Math.min(pages.length, startIdx + 3);
      for (var k = startIdx + 1; k < limit; k++) {
        var np = pages[k];
        if (!np) break;
        if (np.kind === "dialogue") {
          if (!deepReveal) break;
          // In deep reveal mode (for "一道女声响起"), check if a nearby dialogue self-introduces
          var si = _detectSelfIntroInQuote(np._inner || np.text, roster, personaName);
          if (si && !_conflictsWithAddressee(si, addressee) && (!requireNonPro || !si.isProtagonist)) {
            return si;
          }
          continue;
        }
        if (np.kind !== "narration") continue;
        var raw = np._raw || np.text || "";
        // If next paragraph begins with a completely different topic/time jump, stop lookahead
        if (k > startIdx + 1 && /^(?:一个小时后|半小时后|次日|第二天|傍晚|深夜|晚上|上午|下午)/.test(raw.trim())) break;
        var found = _findSubjectSpeakerInText(raw, roster, personaName, { preferFirst: true });
        if (found && !_conflictsWithAddressee(found, addressee) && (!requireNonPro || !found.isProtagonist)) {
          return found;
        }
      }
      return null;
    }

    for (var pi = 0; pi < pages.length; pi++) {
      var pg = pages[pi];
      if (pg.kind === "narration") {
        // Track active non-protagonist subject ONLY when narration explicitly has a non-object actor subject
        var rawN = pg._raw || pg.text || "";
        if (!UNKNOWN_VOICE_CUE_RE.test(rawN)) {
          var nSubj = _findSubjectSpeakerInText(rawN, roster, personaName, { preferFirst: false });
          if (nSubj && !nSubj.isProtagonist && nSubj.actor) {
            activeNonPro = nSubj;
          }
        }
        continue;
      }
      if (pg.kind !== "dialogue") continue;

      if (pg._locked) {
        lastSpeaker = pg._locked;
        if (!pg._locked.isProtagonist && pg._locked.actor) activeNonPro = pg._locked;
        continue;
      }

      var innerTxt = pg._inner || pg.text.replace(/^[“「『"]|[”」』"]$/g, "");
      var selfIntro = _detectSelfIntroInQuote(innerTxt, roster, personaName);
      var addressee = _detectAddresseeInQuote(innerTxt, roster, personaName);

      // Inspect immediately preceding narration page if this dialogue didn't have an inline pre-narration
      var prevNarr = (pi > 0 && pages[pi - 1].kind === "narration") ? pages[pi - 1] : null;
      var prevRaw = prevNarr ? (prevNarr._raw || prevNarr.text || "") : "";
      var prevUnknownVoice = pg._unknownVoice || (!pg._hasInlinePreNarr && !!prevNarr && UNKNOWN_VOICE_CUE_RE.test(prevRaw));
      var prevThirdPronoun = pg._thirdPronoun || (!pg._hasInlinePreNarr && !!prevNarr && THIRD_PERSON_SUBJ_RE.test(prevRaw));

      var preSubj = pg._inlinePre || null;
      var preAdhoc = pg._inlineAdhoc || null;
      if (!preSubj && !prevUnknownVoice && prevNarr && !pg._hasInlinePreNarr) {
        // Check whether previous narration leads directly into this speech (ends with colon, speech/emotion cue, or is the immediately preceding beat)
        preSubj = _findSubjectSpeakerInText(prevRaw, roster, personaName, { preferFirst: false });
        if (!preSubj && !preAdhoc) {
          var pa = _inferAdhocNameFromClause(prevRaw);
          if (pa) preAdhoc = { actor: null, label: pa, isProtagonist: false };
        }
      }

      // If previous narration uses "她/他" as a later clause subject (e.g. "你扶起她。她抿了两口水，抬眼斜睨着你"),
      // compare against the matched subject position rather than object occurrences of "你"!
      if (prevThirdPronoun && preSubj && preSubj.isProtagonist) {
        var lastThirdSubjPos = -1;
        var tRe = /(?:^|[。！？!?\n，,；;——\s])(她|他)(?![们俩的])/g;
        var tm;
        while ((tm = tRe.exec(prevRaw)) !== null) {
          lastThirdSubjPos = tm.index + (tm[0].length - tm[1].length);
        }
        var proSubjPos = typeof preSubj._pos === "number" ? preSubj._pos : -1;
        if (lastThirdSubjPos > proSubjPos) {
          preSubj = null;
        }
      }

      // Indirect question by protagonist ending in period (e.g. "你随口问起她有没有拿到角色。") -> next quote is the answer!
      if (preSubj && preSubj.isProtagonist && prevRaw && /(?:问起|询问|打听|问她|问他)[^：:]*[。]$/.test(prevRaw.trim())) {
        var ansLook = _peekNextNarrAttribution(pi, addressee, true, false);
        if (ansLook) preSubj = ansLook;
      }

      var chosen = null;

      // Priority 1: Explicit self-introduction inside the quote ("我是梁雪娴", "我林婉秋...")
      if (selfIntro) {
        chosen = selfIntro;
      }

      // Priority 2: Explicit pre-narration subject (when not contradicted by opening vocative)
      if (!chosen && preSubj && !_conflictsWithAddressee(preSubj, addressee)) {
        chosen = preSubj;
      }

      // Priority 3: Same-line post-narration subject (e.g. “我左手可好着呢，”你支着身子...)
      if (!chosen && pg._inlinePost && !_conflictsWithAddressee(pg._inlinePost, addressee)) {
        chosen = pg._inlinePost;
      }

      // Priority 4: Pre-narration whitelisted passerby role (e.g. "老编审") before falling through to lookahead
      if (!chosen && preAdhoc && !prevUnknownVoice) {
        chosen = preAdhoc;
      }

      // Priority 4.5: Continuing "她/他" when an active onstage non-protagonist speaker is already established
      // (avoid jumping 2 paragraphs forward onto another character reacting to this line)
      if (!chosen && prevThirdPronoun && !prevUnknownVoice && activeNonPro && !_conflictsWithAddressee(activeNonPro, addressee)) {
        // Still allow immediate next-paragraph reveal ONLY if the very next page directly names someone after "她" at turn start
        var immediateNext = (pi + 1 < pages.length && pages[pi + 1].kind === "narration") ? pages[pi + 1] : null;
        var immRaw = immediateNext ? (immediateNext._raw || immediateNext.text || "") : "";
        var immSp = (!lastSpeaker && immRaw) ? _findSubjectSpeakerInText(immRaw, roster, personaName, { preferFirst: true }) : null;
        if (immSp && !immSp.isProtagonist && !_conflictsWithAddressee(immSp, addressee)) {
          chosen = immSp;
        } else {
          chosen = activeNonPro;
        }
      }

      // Priority 5: Cross-paragraph lookahead (for standalone quotes, "一道女声...", or opening "她..." revealed in next paragraph)
      if (!chosen) {
        var needNonPro = prevThirdPronoun || (prevUnknownVoice && /(?:女声|男声)/.test(prevRaw));
        var lookSp = _peekNextNarrAttribution(pi, addressee, needNonPro, prevUnknownVoice);
        if (lookSp) chosen = lookSp;
      }

      // Priority 6: Ongoing scene speaker / turn-taking fallback (strictly respecting addressee exclusion)
      if (!chosen) {
        if (prevUnknownVoice) {
          chosen = { actor: null, label: /女声/.test(prevRaw) ? "陌生女声" : (/男声/.test(prevRaw) ? "陌生男声" : "对话"), isProtagonist: false };
        } else if (prevThirdPronoun && activeNonPro && !_conflictsWithAddressee(activeNonPro, addressee)) {
          chosen = activeNonPro;
        } else if (addressee && lastSpeaker && _conflictsWithAddressee(lastSpeaker, addressee)) {
          // Speaker is directly addressing the previous speaker -> turn alternation!
          if (lastSpeaker.isProtagonist && activeNonPro && !_conflictsWithAddressee(activeNonPro, addressee)) {
            chosen = activeNonPro;
          } else if (!lastSpeaker.isProtagonist && !_conflictsWithAddressee(protagonistSp, addressee)) {
            chosen = protagonistSp;
          }
        } else if (lastSpeaker && !_conflictsWithAddressee(lastSpeaker, addressee)) {
          chosen = lastSpeaker;
        } else if (activeNonPro && !_conflictsWithAddressee(activeNonPro, addressee)) {
          chosen = activeNonPro;
        } else if (addressee && !addressee.isProtagonist) {
          chosen = protagonistSp;
        } else {
          chosen = { actor: null, label: "对话", isProtagonist: false };
        }
      }

      pg.speaker = chosen.actor || null;
      pg.speakerLabel = chosen.label || "对话";
      pg.isProtagonist = !!chosen.isProtagonist;
      if (chosen.actor || chosen.isProtagonist) {
        lastSpeaker = chosen;
        if (!chosen.isProtagonist && chosen.actor) activeNonPro = chosen;
      }
    }

    // Strip internal parser scratch fields before returning pages
    for (var ci = 0; ci < pages.length; ci++) {
      delete pages[ci]._raw;
      delete pages[ci]._inner;
      delete pages[ci]._locked;
      delete pages[ci]._inlinePre;
      delete pages[ci]._inlinePost;
      delete pages[ci]._inlineAdhoc;
      delete pages[ci]._unknownVoice;
      delete pages[ci]._thirdPronoun;
      delete pages[ci]._hasInlinePreNarr;
    }

    if (U.VN.splitQuotes === false && pages.length > 1) {
      var mergedPages = [];
      for (var mi = 0; mi < paraEntries.length; mi++) {
        var pStart = paraEntries[mi].start;
        var pEnd = (mi + 1 < paraEntries.length) ? paraEntries[mi + 1].start : pages.length;
        if (pEnd <= pStart) continue;
        if (pEnd - pStart === 1) {
          mergedPages.push(pages[pStart]);
          continue;
        }
        var subSlice = pages.slice(pStart, pEnd);
        var dlgHits = subSlice.filter(function (x) { return x.kind === "dialogue"; });
        var primary = dlgHits.find(function (x) { return x.speaker && !x.isProtagonist; }) || dlgHits[0] || subSlice[0];
        mergedPages.push({
          kind: primary.kind,
          speaker: primary.speaker || null,
          speakerLabel: primary.speakerLabel || "旁白",
          isProtagonist: !!primary.isProtagonist,
          mood: primary.mood || "normal",
          text: _stripDanglingMdStars(paraEntries[mi].text || primary.text),
        });
      }
      if (mergedPages.length) pages = mergedPages;
    }

    return pages.length ? pages : [{ kind: "narration", speaker: null, speakerLabel: "旁白", mood: "normal", text: cleaned }];
  }

  U._findActorByName = _findActorByName;
  U._parseTurnIntoPages = _parseTurnIntoPages;
})();

(function () {
  "use strict";
  var U = window.__VN_INTERNAL;
  if (!U) return;
  var VN = U.VN;

  function _emoteSvgForMood(mood) {
    if (mood === "angry") {
      return '<svg class="vn-emote-svg vn-em-angry" viewBox="0 0 56 56"><path d="M12 22 Q22 22 22 12 M44 22 Q34 22 34 12 M12 34 Q22 34 22 44 M44 34 Q34 34 34 44" stroke="#ff4268" stroke-width="5.2" stroke-linecap="round" fill="none"/><path d="M12 22 Q22 22 22 12 M44 22 Q34 22 34 12 M12 34 Q22 34 22 44 M44 34 Q34 34 34 44" stroke="#ffd1dc" stroke-width="1.6" stroke-linecap="round" fill="none"/></svg>';
    }
    if (mood === "shy") {
      return '<svg class="vn-emote-svg vn-em-shy" viewBox="0 0 60 56"><path d="M24 44 C11 34 7 26 7 19 C7 13 11.5 9.5 16.5 9.5 C20 9.5 22.5 11.5 24 14.2 C25.5 11.5 28 9.5 31.5 9.5 C36.5 9.5 41 13 41 19 C41 26 37 34 24 44 Z" fill="#ff6b9d"/><path d="M46 24 C40 19 38 15.5 38 12.2 C38 9.5 40 7.8 42.3 7.8 C44 7.8 45.2 8.8 46 10.2 C46.8 8.8 48 7.8 49.7 7.8 C52 7.8 54 9.5 54 12.2 C54 15.5 52 19 46 24 Z" fill="#ff9ec2"/></svg>';
    }
    if (mood === "happy" || mood === "smug") {
      return '<svg class="vn-emote-svg vn-em-joy" viewBox="0 0 60 56"><path d="M24 4 L28.5 19.5 L44 24 L28.5 28.5 L24 44 L19.5 28.5 L4 24 L19.5 19.5 Z" fill="#ffd166"/><path d="M47 8 L49 15 L56 17 L49 19 L47 26 L45 19 L38 17 L45 15 Z" fill="#fff1a8"/></svg>';
    }
    if (mood === "sad") {
      return '<svg class="vn-emote-svg vn-em-sad" viewBox="0 0 52 56"><path d="M26 6 C26 6 40 24 40 34 A14 14 0 1 1 12 34 C12 24 26 6 26 6 Z" fill="#63b3ff"/><ellipse cx="21" cy="30" rx="3" ry="6" fill="rgba(255,255,255,0.55)" transform="rotate(-18 21 30)"/></svg>';
    }
    if (mood === "surprised") {
      return '<svg class="vn-emote-svg vn-em-shock" viewBox="0 0 56 56"><rect x="14" y="6" width="8" height="26" rx="4" fill="#ffb703"/><circle cx="18" cy="42" r="4.8" fill="#ffb703"/><rect x="31" y="10" width="7.5" height="23" rx="3.75" fill="#ffd166" transform="rotate(10 35 22)"/><circle cx="32.5" cy="42.5" r="4.4" fill="#ffd166"/></svg>';
    }
    if (mood === "serious") {
      return '<svg class="vn-emote-svg vn-em-serious" viewBox="0 0 52 52"><path d="M10 26 L42 26 M26 10 L26 42" stroke="#8ecae6" stroke-width="3" stroke-linecap="round" opacity="0.8"/><circle cx="26" cy="26" r="10" stroke="#a8dadc" stroke-width="2.5" fill="none"/></svg>';
    }
    return "";
  }

  function _animClassForMood(mood) {
    var map = {
      happy: "vn-anim-joy",
      shy: "vn-anim-shy",
      angry: "vn-anim-angry",
      surprised: "vn-anim-shock",
      sad: "vn-anim-sad",
      smug: "vn-anim-smug",
      serious: "vn-anim-serious",
    };
    return map[mood] || "";
  }

  function _resolveSpriteUrl(actor, mood) {
    // Strictly decoupled from square avatar! Only uses dedicated sprites in `sprites/`
    if (!actor || actor.isWorldCard) return { url: null, hasAlpha: false, slotHit: false };
    var sp = actor.sprites || {};
    var slots = sp.slots || {};
    if (mood && slots[mood]) {
      return { url: slots[mood], hasAlpha: /\.(png|webp|gif)(\?|$)/i.test(slots[mood]), slotHit: true };
    }
    var main = slots.normal || sp.sprite_url || sp.main_url || null;
    return { url: main, hasAlpha: !!(main && /\.(png|webp|gif)(\?|$)/i.test(main)), slotHit: false };
  }

  function _syncActorsWithRoster(roster) {
    var byKey = {};
    for (var i = 0; i < roster.length; i++) byKey[roster[i].key] = roster[i];
    VN.lastSpeakers = VN.lastSpeakers
      .filter(function (a) { return a && !a.isWorldCard && byKey[a.key]; })
      .map(function (a) { return byKey[a.key]; });
    for (var p = 0; p < VN.pages.length; p++) {
      var sp = VN.pages[p].speaker;
      if (sp && byKey[sp.key]) VN.pages[p].speaker = byKey[sp.key];
    }
  }

  function _updateSpotlightCast(activeActor) {
    if (!activeActor || !activeActor.key || activeActor.isWorldCard) return;
    var list = VN.lastSpeakers.filter(function (a) { return a.key !== activeActor.key; });
    list.unshift(activeActor);
    VN.lastSpeakers = list.slice(0, 2);
  }

  function _getCurrentFloorInfo(sess) {
    var allMsgs = (sess && Array.isArray(sess.messages)) ? sess.messages : [];
    var lastAsst = null;
    for (var i = allMsgs.length - 1; i >= 0; i--) {
      if (allMsgs[i] && allMsgs[i].role === "assistant") {
        lastAsst = allMsgs[i];
        break;
      }
    }
    var curFloor = lastAsst ? Number(lastAsst.floor) : Number((sess && sess.current_floor) || 0);
    var list = Array.isArray(sess && sess.floor_cgs) ? sess.floor_cgs : [];
    var matched = list.filter(function (c) { return c && c.url && String(c.floor) === String(curFloor); });
    if (!matched.length && sess && sess.current_floor != null && Number(sess.current_floor) !== curFloor) {
      var fallbackFloor = Number(sess.current_floor);
      var fbMatched = list.filter(function (c) { return c && c.url && String(c.floor) === String(fallbackFloor); });
      if (fbMatched.length) {
        curFloor = fallbackFloor;
        matched = fbMatched;
      }
    }
    return { floor: curFloor, cgs: matched };
  }

  function _applySceneBackground(location, timeStr, overrideCgUrl) {
    var loc = String(location || "").trim();
    var period = U._detectTimePeriod(timeStr);
    var cached = VN.sceneCache[loc] || { url: null, category: U._classifySceneCategory(loc), source: "procedural" };
    var stage = document.getElementById("vnStageRoot");
    if (!stage) return;

    stage.setAttribute("data-period", period);
    var slot0 = document.getElementById("vnBgSlot0");
    var slot1 = document.getElementById("vnBgSlot1");
    if (!slot0 || !slot1) return;

    var targetUrl = String(overrideCgUrl || "") || cached.url || "";
    var isCgBg = Boolean(overrideCgUrl);
    var locChanged = !!(loc && loc !== VN.lastLocation);
    var urlChanged = targetUrl !== VN.lastAppliedBgUrl;
    if (locChanged || urlChanged) {
      VN.bgActiveSlot = VN.bgActiveSlot === 0 ? 1 : 0;
      VN.lastLocation = loc;
      if (locChanged) {
        var plate = document.getElementById("vnLocationPlate");
        if (plate) {
          plate.classList.remove("vn-plate-enter");
          void plate.offsetWidth;
          plate.classList.add("vn-plate-enter");
        }
      }
    }

    var activeEl = VN.bgActiveSlot === 0 ? slot0 : slot1;
    var inactiveEl = VN.bgActiveSlot === 0 ? slot1 : slot0;
    if (targetUrl) {
      VN.lastAppliedBgUrl = targetUrl;
      activeEl.innerHTML = "";
      activeEl.style.backgroundImage = 'url("' + targetUrl.replace(/"/g, '\\"') + '")';
      activeEl.classList.remove("vn-bg-proc");
      activeEl.classList.toggle("vn-bg-cg", isCgBg);
    } else if (!activeEl.style.backgroundImage || activeEl.style.backgroundImage === "none" || locChanged || urlChanged) {
      VN.lastAppliedBgUrl = "";
      activeEl.style.backgroundImage = "none";
      activeEl.classList.remove("vn-bg-cg");
      activeEl.classList.add("vn-bg-proc");
      activeEl.innerHTML = U._buildProceduralSvg(cached.category, period);
    }
    activeEl.classList.add("active");
    inactiveEl.classList.remove("active");
  }

  function _triggerSceneResolve(location, timeStr, opts) {
    var loc = String(location || "").trim();
    if (!loc) return Promise.resolve(null);
    opts = opts || {};
    if (!opts.force && (VN.sceneCache[loc] || VN.sceneFetching[loc])) return Promise.resolve(VN.sceneCache[loc] || null);
    VN.sceneFetching[loc] = true;
    return fetch("/api/scenes/resolve", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        location: loc,
        time: timeStr || "",
        allow_online: VN.allowOnline,
        force: !!opts.force,
        pick_index: Number(opts.pick_index || 0),
      }),
    })
      .then(function (r) { return r.json(); })
      .then(function (res) {
        var entry = {
          url: res && res.url ? res.url : null,
          category: (res && res.category) || U._classifySceneCategory(loc),
          source: (res && res.source) || "procedural",
        };
        if (entry.url) {
          return new Promise(function (resolve) {
            var img = new Image();
            img.onload = function () {
              VN.sceneCache[loc] = entry;
              if (VN.mode === "vn") _applySceneBackground(loc, timeStr);
              resolve(entry);
            };
            img.onerror = function () {
              VN.sceneCache[loc] = { url: null, category: entry.category, source: "procedural" };
              if (VN.mode === "vn") _applySceneBackground(loc, timeStr);
              resolve(VN.sceneCache[loc]);
            };
            img.src = entry.url;
          });
        }
        VN.sceneCache[loc] = entry;
        if (VN.mode === "vn") _applySceneBackground(loc, timeStr);
        return entry;
      })
      .catch(function () {
        VN.sceneCache[loc] = { url: null, category: U._classifySceneCategory(loc), source: "procedural" };
        return VN.sceneCache[loc];
      })
      .finally(function () {
        delete VN.sceneFetching[loc];
      });
  }

  function _maybeAutoSpeakPage(page) {
    if (!page || !page.text) return;
    try {
      if (window.ExtCenterUI && typeof window.ExtCenterUI.isVoiceEnabled === "function" && window.ExtCenterUI.isVoiceEnabled()) {
        window.ExtCenterUI.speakDialogueIfEnabled(page, page && page.speaker);
        return;
      }
      if (typeof isTtsAutoReadEnabled === "function" && isTtsAutoReadEnabled() && typeof speakText === "function") {
        speakText(page.text, "vn_p_" + VN.pageIndex);
      }
    } catch (e) {}
  }

  function _stopTypewriter() {
    if (VN.typing && VN.typing.timer) {
      clearTimeout(VN.typing.timer);
      VN.typing.timer = null;
    }
    if (VN.typing) VN.typing.active = false;
  }

  function _finishTypewriter() {
    if (!VN.typing || !VN.typing.active) return false;
    _stopTypewriter();
    var el = document.getElementById("vnAdvText");
    if (el) el.innerHTML = VN.typing.fullHtml;
    var caret = document.getElementById("vnNextCaret");
    if (caret) caret.style.opacity = "1";
    _scheduleAutoAdvance();
    return true;
  }

  function _startTypewriter(pageKey, plainText, fullHtml) {
    _stopTypewriter();
    var el = document.getElementById("vnAdvText");
    if (!el) return;
    var cleanPlain = String(plainText || "")
      .replace(/\*\*([\s\S]+?)\*\*/g, "$1")
      .replace(/\*([\s\S]+?)\*/g, "$1")
      .replace(/^\*+|\*+$/g, "")
      .replace(/`([^`]+)`/g, "$1");
    if (!cleanPlain || cleanPlain.length <= 2) {
      el.innerHTML = fullHtml;
      VN.typing = { active: false, timer: null, fullText: cleanPlain, fullHtml: fullHtml, pos: cleanPlain.length, pageKey: pageKey };
      _scheduleAutoAdvance();
      return;
    }
    VN.typing = { active: true, timer: null, fullText: cleanPlain, fullHtml: fullHtml, pos: 0, pageKey: pageKey };
    el.innerHTML = '<span class="vn-typing-text"></span><span class="vn-typing-cursor">▍</span>';

    function tick() {
      if (!VN.typing || !VN.typing.active || VN.typing.pageKey !== pageKey) return;
      var textEl = el.querySelector(".vn-typing-text");
      if (!textEl) {
        _finishTypewriter();
        return;
      }
      VN.typing.pos += 1;
      var p = VN.typing.pos;
      var txt = VN.typing.fullText;
      if (p >= txt.length) {
        _finishTypewriter();
        return;
      }
      textEl.textContent = txt.slice(0, p);
      var ch = txt.charAt(p - 1);
      var delay = 22;
      if (/[。！？!?]/.test(ch)) delay = 145;
      else if (/[…—]/.test(ch)) delay = 105;
      else if (/[，,、；;：:]/.test(ch)) delay = 72;
      VN.typing.timer = setTimeout(tick, delay);
    }
    tick();
  }

  function _scheduleAutoAdvance() {
    if (VN.autoTimer) clearTimeout(VN.autoTimer);
    if (!VN.autoPlay || VN.mode !== "vn") return;
    if (VN.typing && VN.typing.active) return; // wait for typewriter to finish first
    if (VN.pageIndex >= VN.pages.length - 1) {
      U._stopAutoPlay();
      var ab = document.getElementById("vnAutoBtn");
      if (ab) ab.classList.remove("active");
      return;
    }
    var cur = VN.pages[VN.pageIndex] || { text: "" };
    var delay = Math.max(1600, Math.min(5400, cur.text.length * 52));
    VN.autoTimer = setTimeout(function () {
      if (!VN.autoPlay || VN.mode !== "vn") return;
      vnNextPage();
    }, delay);
  }

  function _renderSpriteFigure(actor, isSpeaking, pageMood, slotIdx, castLen, justSpoke) {
    var touch = VN.touchState[actor.key];
    var effMood = (touch && touch.mood) || pageMood || "normal";
    var resolved = _resolveSpriteUrl(actor, effMood);
    var activeNow = isSpeaking || !!(touch && touch.line);
    var posCls = activeNow ? "vn-speaking" : "vn-listening";
    var sideCls = castLen >= 2 ? (slotIdx === 0 ? " vn-slot-left" : " vn-slot-right") : " vn-slot-center";
    var safeKeyJs = String(actor.key || "").replace(/\\/g, "\\\\").replace(/'/g, "\\'");

    var bodyHtml = "";
    var displaySrc = "";
    var styleCls = "vn-sprite-blend";
    if (resolved.url) {
      var cut = VN.cutoutCache[resolved.url];
      displaySrc = (cut && cut.url) ? cut.url : resolved.url;
      styleCls = (cut && cut.isCutout) ? "vn-sprite-cutout" : "vn-sprite-blend";
      if (!cut && typeof U._requestSpriteCutout === "function") {
        U._requestSpriteCutout(resolved.url);
      }
      bodyHtml =
        '<img class="vn-sprite-img ' + styleCls + '" src="' + U._esc(displaySrc) + '" data-raw-src="' + U._esc(resolved.url) + '" alt="' + U._esc(actor.name) + '" draggable="false" ' +
        'title="轻触角色立绘可播放语音与台词回应" ' +
        'onmousedown="event.stopPropagation()" ' +
        'onclick="vnTouchActor(event,\'' + safeKeyJs + '\')" ' +
        'onerror="vnHandleSpriteImgError(this,\'' + safeKeyJs + '\')" />';
    } else {
      bodyHtml =
        '<div class="vn-sprite-placeholder" onmousedown="event.stopPropagation()" onclick="event.stopPropagation()">' +
        '<div class="vn-ph-initial">' + U._esc((actor.shortName || actor.name || "?").slice(0, 1)) + "</div>" +
        '<div class="vn-ph-name">' + U._esc(actor.shortName || actor.name) + "</div>" +
        '<div class="vn-ph-hint">头像与立绘已独立 · 尚未配置专属立绘</div>' +
        '<div style="display:flex;gap:6px;flex-wrap:wrap;justify-content:center;">' +
        '<button class="btn sm primary" type="button" onclick="event.stopPropagation();vnAutoFetchActiveSprite(\'' + safeKeyJs + '\')">✨ 匹配立绘</button>' +
        '<button class="btn sm" type="button" onclick="event.stopPropagation();vnTriggerPackImport()">📦 导入</button>' +
        "</div>" +
        "</div>";
    }

    var bubbleHtml = (touch && touch.line)
      ? '<div class="vn-touch-bubble" onmousedown="event.stopPropagation()" onclick="event.stopPropagation()">' +
        U._esc(touch.line) +
        "</div>"
      : "";

    return (
      '<div class="vn-actor ' + posCls + sideCls + '" data-actor-key="' + U._esc(actor.key) + '">' +
      bubbleHtml +
      bodyHtml +
      "</div>"
    );
  }

  function _patchSpriteStageInPlace(spriteLayer, cast, page) {
    var sig = cast.map(function (a) {
      var res = _resolveSpriteUrl(a, page.mood || "normal");
      return a.key + ":" + (res.url ? "img" : "ph");
    }).join("|");
    if (spriteLayer.getAttribute("data-cast-sig") !== sig) {
      var figs = [];
      for (var i = 0; i < cast.length; i++) {
        var act = cast[i];
        var speaking = page.kind === "dialogue" && page.speaker && act.key === page.speaker.key;
        figs.push(_renderSpriteFigure(act, speaking, page.mood, i, cast.length, false));
      }
      spriteLayer.setAttribute("data-cast-sig", sig);
      spriteLayer.innerHTML = figs.join("");
      return;
    }
    // Reuse mounted DOM nodes so touch bubbles & speaker focus smoothly transition without jitter!
    var nodes = spriteLayer.querySelectorAll(".vn-actor");
    if (nodes.length !== cast.length) {
      spriteLayer.removeAttribute("data-cast-sig");
      _patchSpriteStageInPlace(spriteLayer, cast, page);
      return;
    }
    for (var j = 0; j < cast.length; j++) {
      var actor = cast[j];
      var el = nodes[j];
      var touch = VN.touchState[actor.key];
      var isSpeaking = page.kind === "dialogue" && page.speaker && actor.key === page.speaker.key;
      var activeNow = isSpeaking || !!(touch && touch.line);
      var sideCls = cast.length >= 2 ? (j === 0 ? "vn-slot-left" : "vn-slot-right") : "vn-slot-center";
      el.className = "vn-actor " + (activeNow ? "vn-speaking " : "vn-listening ") + sideCls;

      var img = el.querySelector(".vn-sprite-img");
      if (img) {
        var effMood = (touch && touch.mood) || page.mood || "normal";
        var resolved = _resolveSpriteUrl(actor, effMood);
        if (resolved.url) {
          var cut = VN.cutoutCache[resolved.url];
          var displaySrc = (cut && cut.url) ? cut.url : resolved.url;
          var styleCls = (cut && cut.isCutout) ? "vn-sprite-cutout" : "vn-sprite-blend";
          if (!cut && typeof U._requestSpriteCutout === "function") {
            U._requestSpriteCutout(resolved.url);
          }
          if (img.getAttribute("src") !== displaySrc) {
            delete img.dataset.retried;
            img.setAttribute("src", displaySrc);
          }
          img.setAttribute("data-raw-src", resolved.url);
          img.className = "vn-sprite-img " + styleCls;
        }
      }

      var curBubble = el.querySelector(".vn-touch-bubble");
      if (touch && touch.line) {
        if (!curBubble) {
          curBubble = document.createElement("div");
          curBubble.className = "vn-touch-bubble";
          curBubble.onmousedown = function (ev) { ev.stopPropagation(); };
          curBubble.onclick = function (ev) { ev.stopPropagation(); };
          el.insertBefore(curBubble, el.firstChild);
        }
        if (curBubble.textContent !== touch.line) curBubble.textContent = touch.line;
      } else if (curBubble) {
        curBubble.remove();
      }
    }
  }

  function _renderVnView(opts) {
    opts = opts || {};
    var root = document.getElementById("vnStageRoot");
    if (!root || typeof DATA === "undefined" || !DATA.active_session) return;
    var sess = DATA.active_session;
    var page = VN.pages[VN.pageIndex] || VN.pages[0] || { kind: "narration", speaker: null, speakerLabel: "旁白", mood: "normal", text: "" };
    var isLastPage = VN.pageIndex >= VN.pages.length - 1;
    var st = sess.state || {};
    var loc = st.location || "未知场景";
    var timeStr = st.time || "";
    var showChoices = !!(isLastPage && !VN.uiHidden && !VN.choicesHidden);
    VN.choicesOpen = showChoices;

    root.classList.toggle("vn-ui-hidden", !!VN.uiHidden);
    root.classList.toggle("vn-fullscreen", !!VN.fullscreen);
    root.classList.toggle("vn-has-choices", showChoices);

    var plate = document.getElementById("vnLocationPlate");
    if (plate) {
      plate.title = loc + (timeStr ? " · " + timeStr : "");
      plate.innerHTML = '<span>📍 ' + U._esc(loc) + "</span>" + (timeStr ? '<span class="vn-plate-time"> · ' + U._esc(timeStr) + "</span>" : "");
    }

    // Only real characters (never world cards, never pure narration) enter the spotlight cast
    var activeKey = "";
    if (page.kind === "dialogue" && page.speaker && !page.speaker.isWorldCard) {
      _updateSpotlightCast(page.speaker);
      activeKey = page.speaker.key;
    }
    var justSwitchedSpeaker = !!(activeKey && activeKey !== VN.lastSpokeActorKey);
    if (activeKey) VN.lastSpokeActorKey = activeKey;

    var spriteLayer = document.getElementById("vnSpriteStage");
    if (spriteLayer) {
      var cast = VN.lastSpeakers.filter(function (a) { return a && !a.isWorldCard; });
      if (!cast.length && page.kind === "dialogue" && page.speaker && !page.speaker.isWorldCard) {
        cast = [page.speaker];
      }
      spriteLayer.classList.toggle("vn-dual", cast.length >= 2);
      _patchSpriteStageInPlace(spriteLayer, cast, page);
    }

    var choicesEl = document.getElementById("vnChoicesOverlay");
    if (choicesEl) {
      var choices = sess.latest_choices || [];
      if (showChoices) {
        var cHtml = choices.map(function (c, idx) {
          return (
            '<button class="vn-choice-bar" type="button" onmousedown="event.stopPropagation()" onclick="event.stopPropagation();vnPickChoice(' + idx + ', this)">' +
            '<span class="vn-choice-idx">' + String.fromCharCode(65 + idx) + "</span>" +
            '<span class="vn-choice-txt">' + U._esc(c) + "</span>" +
            '<span class="vn-choice-state"></span>' +
            "</button>"
          );
        }).join("");
        var apiMode = (typeof isDirectPlayMode === "function" && isDirectPlayMode()) || (typeof isApiMode === "function" && isApiMode());
        choicesEl.innerHTML =
          '<div class="vn-choices-stack" onmousedown="event.stopPropagation()" onclick="event.stopPropagation()">' +
          cHtml +
          '<div class="vn-free-bar" onmousedown="event.stopPropagation()" onclick="event.stopPropagation()">' +
          '<input id="vnFreeInput" type="text" placeholder="' + (apiMode ? "输入你的自由台词或行动（回车直接发送）…" : "输入自由台词或行动（回车复制发往反重力）…") + '" onkeydown="if(event.key===\'Enter\'){event.preventDefault();vnSendFreeAction();}" />' +
          '<button id="vnFreeSendBtn" class="btn sm primary" type="button" onclick="event.stopPropagation();vnSendFreeAction(this)">' + (apiMode ? "⚡ 发送" : "📋 复制") + "</button>" +
          "</div>" +
          "</div>";
        choicesEl.style.display = "flex";
      } else {
        choicesEl.style.display = "none";
        choicesEl.innerHTML = "";
      }
    }

    var advBox = document.getElementById("vnAdvBox");
    if (advBox) {
      advBox.classList.toggle("vn-is-narration", page.kind === "narration");
      advBox.classList.toggle("vn-is-system", page.kind === "system");
      advBox.classList.toggle("vn-is-protagonist", !!(page.kind === "dialogue" && page.isProtagonist));
      var textHtml = typeof renderMarkdown === "function" ? renderMarkdown(page.text) : U._esc(page.text).replace(/\n/g, "<br/>");
      var moodZh = page.kind === "dialogue" ? U._moodZhLabel(page.mood) : "";
      var moodTag = moodZh ? '<span class="vn-mood-chip">' + U._esc(moodZh) + "</span>" : "";
      var voiceQuickHtml = "";
      var hasExplicitVoiceBind = !!(
        VN.voiceManifest &&
        VN.voiceManifest.actor_bindings &&
        page.speakerLabel &&
        VN.voiceManifest.actor_bindings[page.speakerLabel]
      );
      var voiceEligible = !!(
        page.kind === "dialogue" &&
        !page.isProtagonist &&
        ((page.speaker && !page.speaker.isWorldCard) || hasExplicitVoiceBind)
      );
      if (
        voiceEligible &&
        VN.voiceMode !== "off" &&
        typeof U._describeSpeakerVoice === "function"
      ) {
        var vInfo = U._describeSpeakerVoice(page.speaker, page.speakerLabel || "");
        if (vInfo && vInfo.hasVoiceLib) {
          var safeSpJs = String(vInfo.charName || "").replace(/\\/g, "\\\\").replace(/'/g, "\\'");
          var flipLbl = vInfo.gender === "male" ? "⇄♀" : "⇄♂";
          var flipTip = vInfo.gender === "male" ? "性别不对？切换为女声并随机分配" : "性别不对？切换为男声并随机分配";
          var curLabel = vInfo.actorName ? (vInfo.actorName + (vInfo.gender === "male" ? "♂" : "♀")) : "自动声线";
          voiceQuickHtml =
            '<span class="vn-voice-quick-bar" onmousedown="event.stopPropagation()" onclick="event.stopPropagation()">' +
            '<button class="vn-vchip vn-vchip-play" type="button" title="当前声优：' + U._esc(curLabel) + '（点击重听）" onclick="vnReplayCurrentVoice()">🎙️ ' + U._esc(curLabel) + "</button>" +
            '<button class="vn-vchip" type="button" title="不满意这个声音？随机换一位同性别声优并保存" onclick="vnRerollSpeakerVoice(\'' + safeSpJs + '\', false)">🎲 换声</button>' +
            '<button class="vn-vchip" type="button" title="' + flipTip + '" onclick="vnRerollSpeakerVoice(\'' + safeSpJs + '\', true)">' + flipLbl + "</button>" +
            '<button class="vn-vchip vn-vchip-icon" type="button" title="打开语音库手动挑选声优" onclick="if(typeof openVoicePackModal===\'function\') openVoicePackModal(\'' + safeSpJs + '\')">🎧</button>' +
            "</span>";
        }
      }
      var badgeHtml =
        page.kind === "narration"
          ? '<div class="vn-speaker-badge vn-badge-narr">✦ 旁白</div>'
          : page.kind === "system"
          ? '<div class="vn-speaker-badge vn-badge-sys">⚡ 系统提示</div>'
          : '<div class="vn-speaker-wrap"><div class="vn-speaker-badge' + (page.isProtagonist ? " vn-badge-pro" : "") + '">' + U._esc(page.speakerLabel || "对话") + moodTag + "</div>" + voiceQuickHtml + "</div>";
      var choiceToggle = isLastPage
        ? '<button class="vn-mini-btn vn-choice-toggle" type="button" onclick="event.stopPropagation();vnToggleChoicesOverlay()" title="显示或收起行动选项">' + (VN.choicesHidden ? "展开选项" : "收起选项") + "</button>"
        : "";
      var pageKey = VN.turnKey + ":" + VN.pageIndex;
      var shouldType = !opts.skipTyping && VN.typing.pageKey !== pageKey && !showChoices;

      advBox.innerHTML =
        '<div class="vn-adv-header">' +
        badgeHtml +
        '<div class="vn-page-controls" onmousedown="event.stopPropagation()" onclick="event.stopPropagation()">' +
        choiceToggle +
        '<button class="vn-mini-btn" type="button" title="上一句 (←)" onclick="vnPrevPage()" ' + (VN.pageIndex <= 0 ? "disabled" : "") + ">◀</button>" +
        '<span class="vn-page-num">' + (VN.pageIndex + 1) + " / " + VN.pages.length + "</span>" +
        '<button class="vn-mini-btn" type="button" title="下一句 (Space)" onclick="vnNextPage()" ' + (isLastPage ? "disabled" : "") + ">▶</button>" +
        "</div>" +
        "</div>" +
        '<div id="vnAdvText" class="vn-adv-text">' + (shouldType ? "" : textHtml) + "</div>" +
        '<div class="vn-adv-foot">' +
        '<span class="meta-text" style="font-size:11px;">' + (isLastPage ? "本轮已读完 · 右键隐藏界面 / 滚轮上滑回看" : "点击对话框或按 Space 继续 · 右键隐藏界面") + "</span>" +
        (isLastPage ? "" : '<span id="vnNextCaret" class="vn-next-caret">▼</span>') +
        "</div>";

      if (shouldType) {
        _startTypewriter(pageKey, page.text, textHtml);
      } else if (VN.typing.pageKey !== pageKey) {
        _stopTypewriter();
        VN.typing = { active: false, timer: null, fullText: page.text, fullHtml: textHtml, pos: String(page.text || "").length, pageKey: pageKey };
      }
    }

    var autoBtn = document.getElementById("vnAutoBtn");
    if (autoBtn) autoBtn.classList.toggle("active", !!VN.autoPlay);
    var fsBtn = document.getElementById("vnFullscreenBtn");
    if (fsBtn) {
      fsBtn.classList.toggle("active", !!VN.fullscreen);
      fsBtn.textContent = VN.fullscreen ? "🗗 退出全屏" : "⛶ 全屏";
    }
    var exitModeBtn = document.getElementById("vnExitModeBtn");
    if (exitModeBtn) exitModeBtn.style.display = VN.fullscreen ? "inline-flex" : "none";
    var onlineBtn = document.getElementById("vnOnlineBtn");
    if (onlineBtn) onlineBtn.textContent = VN.allowOnline ? "🌐 自动寻图：开" : "📴 自动寻图：关";
    var qSplitBtn = document.getElementById("vnQuoteSplitBtn");
    if (qSplitBtn) qSplitBtn.textContent = VN.splitQuotes !== false ? "💬 台词拆页：按引号拆句" : "📄 台词拆页：整段显示";
    var voiceBtn = document.getElementById("vnVoiceBtn");
    if (voiceBtn) {
      var hasPack = !!(VN.voiceManifest && (VN.voiceManifest.has_any_voice || VN.voiceManifest.online_ready || VN.voiceManifest.installed));
      var vLbl = VN.voiceMode === "off"
        ? "🔇 舞台音效：关"
        : (VN.voiceMode === "neural"
          ? "🗣️ 音效：语音包 / Edge神经"
          : (hasPack ? "🎧 音效：剧场角色语音（已就绪）" : "🔔 音效：清脆翻页（方案B）"));
      voiceBtn.textContent = vLbl;
      voiceBtn.classList.toggle("active", VN.voiceMode !== "off");
    }

    var floorCgInfo = _getCurrentFloorInfo(sess);
    if (VN.floorCgFloor !== floorCgInfo.floor) {
      VN.floorCgFloor = floorCgInfo.floor;
      VN.floorCgIndex = 0;
      VN.floorCgShowBg = true;
    }
    var curCgs = floorCgInfo.cgs;
    var activeCg = curCgs.length ? curCgs[Math.max(0, Math.min(curCgs.length - 1, VN.floorCgIndex))] : null;
    var showingFloorCg = Boolean(activeCg && VN.floorCgShowBg);
    root.classList.toggle("vn-cg-active", showingFloorCg);

    var cgBar = document.getElementById("vnFloorCgBar");
    if (cgBar) {
      if (activeCg && !VN.uiHidden) {
        var cgIdSafe = String(activeCg.id || "").replace(/\\/g, "\\\\").replace(/'/g, "\\'");
        var cgFnSafe = String(activeCg.filename || "").replace(/\\/g, "\\\\").replace(/'/g, "\\'");
        var multiBtns = curCgs.length > 1
          ? '<button class="vn-cg-pill-btn" type="button" title="上一张 CG" onclick="vnCycleFloorCg(-1)">◀</button>' +
            '<span class="vn-cg-pill-cnt">' + (Math.min(curCgs.length - 1, VN.floorCgIndex) + 1) + "/" + curCgs.length + "</span>" +
            '<button class="vn-cg-pill-btn" type="button" title="下一张 CG" onclick="vnCycleFloorCg(1)">▶</button>'
          : "";
        cgBar.innerHTML =
          '<span class="vn-cg-pill-tag">🖼️ F' + floorCgInfo.floor + " 剧情 CG</span>" +
          multiBtns +
          '<button class="vn-cg-pill-btn" type="button" title="灯箱全屏查看原图" onclick="if(typeof openFloorCgLightbox===\'function\') openFloorCgLightbox(\'' + cgIdSafe + '\')">🔍 放大</button>' +
          '<button class="vn-cg-pill-btn" type="button" title="在事件 CG 与场景立绘间切换" onclick="vnToggleFloorCgMode()">' + (showingFloorCg ? "👤 切立绘" : "🖼️ 看 CG") + "</button>" +
          '<button class="vn-cg-pill-btn" type="button" title="使用外部生图引擎重绘本楼 CG" onclick="if(typeof triggerFloorCgFromStage===\'function\') triggerFloorCgFromStage(' + floorCgInfo.floor + ', { redrawFromId: \'' + cgIdSafe + '\' })">🎨</button>' +
          '<button class="vn-cg-pill-btn danger" type="button" title="删除此剧情 CG" onclick="if(typeof deleteFloorCg===\'function\') deleteFloorCg(\'' + cgIdSafe + '\', \'' + cgFnSafe + '\')">🗑️</button>';
        cgBar.style.display = "inline-flex";
      } else {
        cgBar.style.display = "none";
        cgBar.innerHTML = "";
      }
    }

    _applySceneBackground(loc, timeStr, showingFloorCg ? activeCg.url : "");
    if (!showingFloorCg) {
      _triggerSceneResolve(loc, timeStr);
    }
    _scheduleAutoAdvance();
  }

  function renderVnStage(body, sess) {
    var allMsgs = sess.messages || [];
    var lastAsst = null;
    for (var i = allMsgs.length - 1; i >= 0; i--) {
      if (allMsgs[i].role === "assistant") {
        lastAsst = allMsgs[i];
        break;
      }
    }
    var st = sess.state || {};
    var turnKey = sess.id + ":" + sess.active_branch + ":" + (VN.splitQuotes !== false ? "sq1:" : "sq0:") + (lastAsst ? (lastAsst.id + ":" + (lastAsst.active_swipe || 0) + ":" + String(lastAsst.content || "").length) : "empty");
    if (VN.sessionKey !== sess.id) {
      VN.sessionKey = sess.id;
      VN.lastSpeakers = [];
      VN.lastLocation = "";
      VN.lastAppliedBgUrl = "";
      VN.choicesHidden = false;
    }
    var roster = U._collectActorRoster(sess);
    VN.currentRoster = roster;
    var isNewTurn = VN.turnKey !== turnKey;
    if (isNewTurn) {
      VN.turnKey = turnKey;
      VN.pages = U._parseTurnIntoPages(sess, lastAsst ? lastAsst.content : "", st.mood || "");
      VN.pageIndex = 0;
      VN.choicesHidden = false;
      VN.lastSpokeActorKey = "";
    } else {
      _syncActorsWithRoster(roster);
    }

    // Preserve mounted DOM across live-sync refreshes so modals, file pickers & bg transitions never reset!
    if (!body.querySelector("#vnStageRoot")) {
      body.innerHTML =
        '<div id="vnStageRoot" class="vn-stage-root" onclick="vnHandleStageClick(event)" oncontextmenu="return vnHandleContextMenu(event)" onwheel="vnHandleWheel(event)">' +
        '  <div class="vn-bg-layer">' +
        '    <div id="vnBgSlot0" class="vn-bg-slot active"></div>' +
        '    <div id="vnBgSlot1" class="vn-bg-slot"></div>' +
        '    <div class="vn-time-tint"></div>' +
        "  </div>" +
        '  <div class="vn-top-strip">' +
        '    <div id="vnLocationPlate" class="vn-location-plate"></div>' +
        '    <div class="vn-hud-bar" onmousedown="event.stopPropagation()" onclick="event.stopPropagation()">' +
        '      <button id="vnFullscreenBtn" class="vn-hud-btn" type="button" onclick="vnToggleFullscreen()" title="切换 Galgame 全屏沉浸模式 (F / Esc)">⛶ 全屏</button>' +
        '      <button class="vn-hud-btn" type="button" onclick="vnToggleBacklog()" title="查看完整对话历史 (滚轮上滑)">📜 回看</button>' +
        '      <button id="vnAutoBtn" class="vn-hud-btn" type="button" onclick="vnToggleAutoPlay()" title="自动翻页播放">⏩ 自动</button>' +
        '      <button class="vn-hud-btn" type="button" onclick="vnQuickSave()" title="快速保存到 vn_quick 槽位">💾 快存</button>' +
        '      <button class="vn-hud-btn" type="button" onclick="vnQuickLoad()" title="读取 vn_quick 槽位">📂 快读</button>' +
        '      <button class="vn-hud-btn" type="button" onclick="vnToggleUiHidden()" title="隐藏界面纯享背景与立绘 (H / 右键)">👁️ 隐藏</button>' +
        '      <div class="vn-menu-wrap">' +
        '        <button id="vnStageMenuBtn" class="vn-hud-btn" type="button" onclick="vnToggleStageMenu(event)" title="立绘选图、裁剪、背景、图源测速与语音包设置">🎨 舞台 ▾</button>' +
        '        <div id="vnStageMenu" class="vn-stage-menu" style="display:none;" onclick="event.stopPropagation()">' +
        '          <button class="vn-menu-item" type="button" onclick="vnCloseStageMenu();vnOpenSpriteCandidatePicker()">🔎 多源选立绘 / 换图</button>' +
        '          <button class="vn-menu-item" type="button" onclick="vnCloseStageMenu();vnOpenSpriteCropper()">✂️ 裁剪当前立绘（对准人脸）</button>' +
        '          <button class="vn-menu-item" type="button" onclick="vnCloseStageMenu();vnOpenSceneCandidatePicker()">🖼️ 多源选场景背景</button>' +
        '          <button class="vn-menu-item" type="button" onclick="vnCloseStageMenu();vnTriggerCurrentFloorCg()">🎨 绘制本楼 16:9 剧情 CG</button>' +
        '          <button class="vn-menu-item" type="button" onclick="vnCloseStageMenu();vnTriggerSceneUpload()">📁 上传本地场景图</button>' +
        '          <button class="vn-menu-item" type="button" onclick="vnCloseStageMenu();vnTriggerPackImport()">📦 导入角色立绘包 (.zip/多图)</button>' +
        '          <button class="vn-menu-item" type="button" onclick="vnCloseStageMenu();vnAutoPopulateAll()">✨ 一键全团自动配图</button>' +
        '          <div class="vn-menu-sep"></div>' +
        '          <button class="vn-menu-item" type="button" onclick="vnCloseStageMenu();if(typeof openImageSourcesModal===\'function\') openImageSourcesModal()">🌐 图源测速与自定义添加</button>' +
        '          <button class="vn-menu-item" type="button" onclick="vnCloseStageMenu();if(typeof openVoicePackModal===\'function\') openVoicePackModal()">🎧 通用语音包（兼容 BA / 自备包）</button>' +
        '          <button id="vnVoiceBtn" class="vn-menu-item" type="button" onclick="vnCycleVoiceMode()">🔔 音效：清脆翻页（方案B）</button>' +
        '          <button id="vnQuoteSplitBtn" class="vn-menu-item" type="button" onclick="toggleVnQuoteSplitMode()">💬 台词拆页：按引号拆句</button>' +
        '          <button id="vnOnlineBtn" class="vn-menu-item" type="button" onclick="vnToggleOnlineFetch()">🌐 自动寻图：开</button>' +
        '        </div>' +
        '      </div>' +
        '      <button id="vnExitModeBtn" class="vn-hud-btn" type="button" style="display:none" onclick="setStageDisplayMode(\'scroll\')" title="退出 Galgame 返回卷轴模式">📜 卷轴</button>' +
        "    </div>" +
        "  </div>" +
        '  <div id="vnFloorCgBar" class="vn-floor-cg-bar" style="display:none;" onmousedown="event.stopPropagation()" onclick="event.stopPropagation()"></div>' +
        '  <div id="vnBusyBanner" class="vn-busy-banner" style="display:none;"></div>' +
        '  <div id="vnSpriteStage" class="vn-sprite-stage"></div>' +
        '  <div id="vnChoicesOverlay" class="vn-choices-overlay" style="display:none;" onmousedown="event.stopPropagation()" onclick="event.stopPropagation()"></div>' +
        '  <div id="vnAdvBox" class="vn-adv-box"></div>' +
        '  <input id="vnSpritePackInput" type="file" multiple accept=".zip,image/png,image/webp,image/jpeg,image/gif" style="display:none" onchange="vnHandlePackFiles(this.files);this.value=\'\';" />' +
        '  <input id="vnSceneUploadInput" type="file" accept="image/png,image/webp,image/jpeg,image/gif" style="display:none" onchange="vnHandleSceneUpload(this.files);this.value=\'\';" />' +
        '  <div id="vnBacklogModal" class="vn-backlog-modal" style="display:none;" onmousedown="event.stopPropagation()" onclick="event.stopPropagation();if(event.target===this)vnToggleBacklog(false)"></div>' +
        "</div>";
    }

    _renderVnView({ skipTyping: !isNewTurn });
  }

  U._renderVnView = _renderVnView;
  U._finishTypewriter = _finishTypewriter;
  U._stopTypewriter = _stopTypewriter;
  U._triggerSceneResolve = _triggerSceneResolve;
  U._applySceneBackground = _applySceneBackground;
  U._maybeAutoSpeakPage = _maybeAutoSpeakPage;
  window.renderVnStage = renderVnStage;
})();

(function () {
  "use strict";
  var U = window.__VN_INTERNAL;
  if (!U) return;
  var VN = U.VN;
  var _lastWheelTs = 0;

  function _getActiveRealActor() {
    var page = VN.pages[VN.pageIndex] || VN.pages[0];
    if (page && page.speaker && !page.speaker.isWorldCard) return page.speaker;
    for (var i = 0; i < VN.lastSpeakers.length; i++) {
      if (VN.lastSpeakers[i] && !VN.lastSpeakers[i].isWorldCard) return VN.lastSpeakers[i];
    }
    for (var j = 0; j < VN.currentRoster.length; j++) {
      if (VN.currentRoster[j] && !VN.currentRoster[j].isWorldCard) return VN.currentRoster[j];
    }
    return null;
  }

  function vnHandleStageClick(ev) {
    vnCloseStageMenu();
    if (VN.uiHidden) {
      VN.uiHidden = false;
      U._renderVnView({ skipTyping: true });
      return;
    }
    if (VN.choicesOpen || VN.backlogOpen) return;
    if (ev && ev.target && ev.target.closest && ev.target.closest("button,input,textarea,a,.vn-hud-bar,.vn-floor-cg-bar,.vn-stage-menu,.vn-choices-overlay,.vn-choices-stack,.vn-backlog-modal,.vn-sprite-img,.vn-sprite-placeholder,.vn-touch-bubble")) {
      return;
    }
    // Commercial Galgame feel: first click completes typing immediately; second click advances page
    if (typeof U._finishTypewriter === "function" && U._finishTypewriter()) {
      return;
    }
    vnNextPage();
  }

  function vnToggleStageMenu(ev) {
    if (ev) ev.stopPropagation();
    var m = document.getElementById("vnStageMenu");
    if (!m) return;
    m.style.display = (m.style.display === "flex") ? "none" : "flex";
  }

  function vnCloseStageMenu() {
    var m = document.getElementById("vnStageMenu");
    if (m) m.style.display = "none";
  }

  function _setVnBusy(msg) {
    var el = document.getElementById("vnBusyBanner");
    if (!el) return;
    if (msg) {
      el.innerHTML = '<span class="mp-spinner"></span><span>' + U._esc(msg) + "</span>";
      el.style.display = "flex";
    } else {
      el.style.display = "none";
      el.innerHTML = "";
    }
  }

  function vnHandleContextMenu(ev) {
    vnCloseStageMenu();
    if (VN.backlogOpen) return true;
    if (ev && ev.target && ev.target.closest && ev.target.closest("input,textarea")) return true;
    if (ev) ev.preventDefault();
    vnToggleUiHidden();
    return false;
  }

  function vnHandleWheel(ev) {
    if (!ev || VN.backlogOpen || VN.uiHidden) return;
    if (ev.target && ev.target.closest && ev.target.closest(".vn-choices-overlay,.vn-backlog-modal,.vn-stage-menu")) {
      return;
    }
    var advText = ev.target && ev.target.closest ? ev.target.closest(".vn-adv-text") : null;
    if (advText && advText.scrollHeight > advText.clientHeight + 6) {
      var atTop = advText.scrollTop <= 2;
      var atBottom = advText.scrollTop + advText.clientHeight >= advText.scrollHeight - 4;
      if ((ev.deltaY > 0 && !atBottom) || (ev.deltaY < 0 && !atTop)) return;
    }
    var now = Date.now();
    if (now - _lastWheelTs < 240) return;
    if (ev.deltaY < -24) {
      _lastWheelTs = now;
      ev.preventDefault();
      vnToggleBacklog(true);
    } else if (ev.deltaY > 24 && !VN.choicesOpen) {
      _lastWheelTs = now;
      ev.preventDefault();
      if (typeof U._finishTypewriter === "function" && U._finishTypewriter()) return;
      vnNextPage();
    }
  }

  function vnNextPage() {
    if (typeof U._finishTypewriter === "function" && U._finishTypewriter()) {
      return;
    }
    if (VN.pageIndex < VN.pages.length - 1) {
      if (window.ExtCenterUI && typeof window.ExtCenterUI.stopVoice === "function") {
        window.ExtCenterUI.stopVoice();
      }
      VN.pageIndex += 1;
      U._renderVnView();
      var nextPage = VN.pages[VN.pageIndex];
      if (typeof U._playDialoguePageAudio === "function") {
        U._playDialoguePageAudio(nextPage, false);
      }
      U._maybeAutoSpeakPage(nextPage);
    }
  }

  function vnPrevPage() {
    if (VN.pageIndex > 0) {
      if (window.ExtCenterUI && typeof window.ExtCenterUI.stopVoice === "function") {
        window.ExtCenterUI.stopVoice();
      }
      if (typeof U._stopTypewriter === "function") U._stopTypewriter();
      VN.pageIndex -= 1;
      U._renderVnView({ skipTyping: true });
      if (typeof U._playPageFlipSfx === "function") U._playPageFlipSfx("narr");
    }
  }

  function vnToggleFullscreen(forceState) {
    var next = typeof forceState === "boolean" ? forceState : !VN.fullscreen;
    VN.fullscreen = next;
    if (typeof U._syncMobileFullscreenOrientation === "function") {
      U._syncMobileFullscreenOrientation(next);
    }
    try {
      if (next) {
        var el = document.getElementById("vnStageRoot") || document.documentElement;
        if (el && el.requestFullscreen && !document.fullscreenElement && !(window.AgyAndroid)) {
          el.requestFullscreen().catch(function () {});
        }
      } else {
        U._exitNativeFullscreenIfNeeded();
      }
    } catch (e) {}
    U._renderVnView({ skipTyping: true });
    var isTouch = ("ontouchstart" in window) || !!window.AgyAndroid;
    U._notify(
      next
        ? (isTouch ? "⛶ 已切入横屏全屏（点「退出全屏」或返回键退出）" : "⛶ 已进入 Galgame 全屏模式（按 Esc 退出）")
        : "🗗 已退出全屏模式"
    );
  }

  document.addEventListener("fullscreenchange", function () {
    if (!document.fullscreenElement && VN.fullscreen && !window.AgyAndroid) {
      VN.fullscreen = false;
      if (typeof U._syncMobileFullscreenOrientation === "function") {
        U._syncMobileFullscreenOrientation(false);
      }
      U._renderVnView({ skipTyping: true });
    }
  });

  function vnToggleChoicesOverlay() {
    VN.choicesHidden = !VN.choicesHidden;
    U._renderVnView({ skipTyping: true });
  }

  function vnToggleAutoPlay() {
    var restarted = false;
    if (VN.autoPlay) {
      U._stopAutoPlay();
      U._notify("⏸ 已关闭自动播放");
    } else {
      if (VN.pages.length <= 1) {
        U._notify("ℹ️ 本轮仅 1 句台词，无需自动翻页");
        return;
      }
      if (VN.pageIndex >= VN.pages.length - 1) {
        VN.pageIndex = 0;
        restarted = true;
      }
      VN.autoPlay = true;
      U._notify("⏩ 已开启 Galgame 自动播放");
    }
    U._renderVnView({ skipTyping: !restarted });
  }

  function vnToggleUiHidden() {
    VN.uiHidden = !VN.uiHidden;
    U._renderVnView({ skipTyping: true });
  }

  function vnToggleOnlineFetch() {
    VN.allowOnline = !VN.allowOnline;
    try {
      localStorage.setItem("agy_tavern_vn_online_fetch", VN.allowOnline ? "1" : "0");
    } catch (e) {}
    VN.sceneCache = {};
    VN.lastAppliedBgUrl = "";
    U._notify(VN.allowOnline ? "🌐 已开启免 Key 联网寻图，正在刷新当前场景…" : "📴 已切换为纯本地/程序化背景模式");
    U._renderVnView({ skipTyping: true });
  }

  function vnToggleBacklog(forceOpen) {
    VN.backlogOpen = typeof forceOpen === "boolean" ? forceOpen : !VN.backlogOpen;
    var modal = document.getElementById("vnBacklogModal");
    if (!modal || typeof DATA === "undefined" || !DATA.active_session) return;
    if (!VN.backlogOpen) {
      modal.style.display = "none";
      return;
    }
    var msgs = DATA.active_session.messages || [];
    var cgByFloor = {};
    (Array.isArray(DATA.active_session.floor_cgs) ? DATA.active_session.floor_cgs : []).forEach(function (cg) {
      if (!cg || !cg.url) return;
      var fk = String(cg.floor);
      if (!cgByFloor[fk]) cgByFloor[fk] = [];
      cgByFloor[fk].push(cg);
    });
    // Archived (压缩旧剧情) floors are folded by default; expand on demand.
    var archivedCount = 0;
    msgs.forEach(function (m) { if (m && m.archived_dossier_id) archivedCount += 1; });
    var showArchived = Boolean(VN.backlogShowArchived);
    var renderRow = function (m) {
      var who = m.role === "user" ? (DATA.active_session.persona_name || "主角") : (DATA.active_session.character_name || "剧场");
      var body = String(m.content || "").replace(/<tavern_meta>[\s\S]*?(<\/tavern_meta>|$)/gi, "").trim();
      var archTag = m.archived_dossier_id ? ' <span class="vn-backlog-arch-tag">已压缩</span>' : "";
      var fcgs = cgByFloor[String(m.floor)] || [];
      var cgStrip = fcgs.length
        ? '<div class="vn-backlog-cg-row">' + fcgs.map(function (cg) {
            var cid = String(cg.id || "").replace(/\\/g, "\\\\").replace(/'/g, "\\'");
            return '<button type="button" class="vn-backlog-cg-thumb" title="点击灯箱放大查看剧情 CG" onclick="event.stopPropagation();if(typeof openFloorCgLightbox===\'function\') openFloorCgLightbox(\'' + cid + '\')"><img src="' + U._esc(cg.url) + '" alt="F' + (m.floor || 0) + ' CG" loading="lazy" /><span>🖼️ CG</span></button>';
          }).join("") + "</div>"
        : "";
      return (
        '<div class="vn-backlog-item' + (m.archived_dossier_id ? " archived" : "") + '">' +
        '<div class="vn-backlog-who">F' + (m.floor || 0) + " · " + U._esc(who) + archTag + "</div>" +
        '<div class="vn-backlog-txt">' + U._esc(body).replace(/\n/g, "<br/>") + "</div>" +
        cgStrip +
        "</div>"
      );
    };
    var foldBtn = archivedCount
      ? '<button type="button" class="vn-backlog-fold" onclick="event.stopPropagation();vnToggleBacklogArchived()">' +
        (showArchived ? "▲ 收起 " + archivedCount + " 楼已压缩旧剧情" : "🗜️ 已折叠 " + archivedCount + " 楼已压缩旧剧情（点击展开回看）") +
        "</button>"
      : "";
    var rows = foldBtn + msgs.filter(function (m) { return showArchived || !(m && m.archived_dossier_id); }).map(renderRow).join("");
    modal.innerHTML =
      '<div class="vn-backlog-card">' +
      '<div class="av-modal-head"><h3>📜 历史台词回看 (Backlog)</h3><button class="btn sm" type="button" onclick="vnToggleBacklog(false)">✕</button></div>' +
      '<div class="vn-backlog-list">' + (rows || '<div class="meta-text">暂无历史记录</div>') + "</div>" +
      "</div>";
    modal.style.display = "flex";
  }

  function vnToggleBacklogArchived() {
    VN.backlogShowArchived = !VN.backlogShowArchived;
    if (VN.backlogOpen) vnToggleBacklog(true);
  }
  window.vnToggleBacklogArchived = vnToggleBacklogArchived;

  function vnToggleFloorCgMode() {
    VN.floorCgShowBg = !VN.floorCgShowBg;
    VN.lastAppliedBgUrl = "";
    U._renderVnView({ skipTyping: true });
    U._notify(VN.floorCgShowBg ? "🖼️ 已切换为当前楼层 16:9 剧情 CG 展示" : "👤 已切回场景背景与角色立绘");
  }
  window.vnToggleFloorCgMode = vnToggleFloorCgMode;

  function vnCycleFloorCg(delta) {
    if (typeof DATA === "undefined" || !DATA.active_session) return;
    var list = Array.isArray(DATA.active_session.floor_cgs) ? DATA.active_session.floor_cgs : [];
    var matched = list.filter(function (c) { return c && c.url && String(c.floor) === String(VN.floorCgFloor); });
    if (matched.length < 2) return;
    VN.floorCgIndex = (VN.floorCgIndex + (delta || 1) + matched.length) % matched.length;
    VN.floorCgShowBg = true;
    VN.lastAppliedBgUrl = "";
    U._renderVnView({ skipTyping: true });
  }
  window.vnCycleFloorCg = vnCycleFloorCg;

  function vnTriggerCurrentFloorCg() {
    if (typeof DATA === "undefined" || !DATA.active_session) return;
    var fl = VN.floorCgFloor != null ? Number(VN.floorCgFloor) : Number(DATA.active_session.current_floor || 0);
    if (typeof triggerFloorCgFromStage === "function") {
      triggerFloorCgFromStage(fl);
    }
  }
  window.vnTriggerCurrentFloorCg = vnTriggerCurrentFloorCg;

  async function vnQuickSave() {
    try {
      await api("/api/session/save", { slot: "vn_quick", note: "Galgame 快速存档" });
      U._notify("💾 已快速存档至槽位 [vn_quick]");
    } catch (e) {
      U._notify("❌ 快存失败：" + e.message);
    }
  }

  async function vnQuickLoad() {
    try {
      await api("/api/session/load", { slot: "vn_quick" });
      VN.turnKey = "";
      U._notify("📂 已快速读档 [vn_quick]");
      if (typeof refresh === "function") await refresh(true);
    } catch (e) {
      U._notify("⚠️ 尚未创建快存槽位 [vn_quick]");
    }
  }

  function _applyFreshSpriteInfoLocally(actorKey, res) {
    if (!actorKey || !res || !res.slots) return;
    var fresh = {
      key: actorKey,
      sprite_url: res.sprite_url || res.main_url || (res.slots && res.slots.normal) || null,
      main_url: res.main_url || res.sprite_url || null,
      has_dedicated_sprite: !!res.has_dedicated_sprite || Object.keys(res.slots || {}).length > 0,
      has_alpha: !!res.has_alpha,
      slots: res.slots || {},
    };
    VN.cutoutCache = {};
    var lists = [VN.currentRoster || [], VN.lastSpeakers || []];
    for (var li = 0; li < lists.length; li++) {
      for (var i = 0; i < lists[li].length; i++) {
        if (lists[li][i] && lists[li][i].key === actorKey) lists[li][i].sprites = fresh;
      }
    }
    for (var p = 0; p < (VN.pages || []).length; p++) {
      if (VN.pages[p] && VN.pages[p].speaker && VN.pages[p].speaker.key === actorKey) {
        VN.pages[p].speaker.sprites = fresh;
      }
    }
    var layer = document.getElementById("vnSpriteStage");
    if (layer) layer.removeAttribute("data-cast-sig");
    if (VN.mode === "vn" && typeof U._renderVnView === "function") {
      U._renderVnView({ skipTyping: true });
    }
  }

  async function vnHandleSpriteImgError(imgEl, actorKey) {
    if (!imgEl || !actorKey) return;
    if (!imgEl.dataset.retried) {
      imgEl.dataset.retried = "1";
      try {
        var r = await fetch("/api/sprites/list?key=" + encodeURIComponent(actorKey), { cache: "no-store" });
        if (r.ok) {
          var info = await r.json();
          var freshUrl = info && (info.sprite_url || (info.slots && info.slots.normal));
          if (freshUrl && freshUrl !== imgEl.getAttribute("data-raw-src")) {
            _applyFreshSpriteInfoLocally(actorKey, info);
            return;
          }
        }
      } catch (_err) {}
    }
    // Graceful fallback placeholder if sprite truly disappeared or failed to decode
    var wrap = imgEl.closest(".vn-actor");
    if (!wrap) return;
    var actName = imgEl.getAttribute("alt") || "角色";
    var safeKeyJs = String(actorKey).replace(/\\/g, "\\\\").replace(/'/g, "\\'");
    imgEl.outerHTML =
      '<div class="vn-sprite-placeholder" onmousedown="event.stopPropagation()" onclick="event.stopPropagation()">' +
      '<div class="vn-ph-initial">' + U._esc(actName.slice(0, 1)) + "</div>" +
      '<div class="vn-ph-name">' + U._esc(actName) + "</div>" +
      '<div class="vn-ph-hint">立绘加载失效，点击重新选图或刷新</div>' +
      '<div style="display:flex;gap:6px;flex-wrap:wrap;justify-content:center;">' +
      '<button class="btn sm primary" type="button" onclick="event.stopPropagation();vnAutoFetchActiveSprite(\'' + safeKeyJs + '\')">✨ 重新选立绘</button>' +
      "</div>" +
      "</div>";
  }

  function vnOpenSpriteCandidatePicker(explicitKey) {
    var actor = null;
    if (explicitKey) {
      for (var i = 0; i < VN.currentRoster.length; i++) {
        if (VN.currentRoster[i].key === explicitKey) { actor = VN.currentRoster[i]; break; }
      }
    }
    if (!actor) actor = _getActiveRealActor();
    if (!actor || !actor.key) {
      U._notify("ℹ️ 当前暂无在场角色（请先翻到角色台词页）");
      return;
    }
    if (typeof openMediaPickerModal !== "function") {
      vnAutoFetchActiveSprite(actor.key);
      return;
    }
    var curUrl = (actor.sprites && actor.sprites.slots && actor.sprites.slots.normal) || (actor.sprites && actor.sprites.sprite_url) || "";
    var boundKey = actor.key;
    openMediaPickerModal({
      kind: "sprite",
      target_key: boundKey,
      name: actor.shortName || actor.name,
      description: actor.description || "",
      personality: actor.personality || "",
      role: actor.role || "",
      current_url: curUrl,
      onApplied: async function (res) {
        _applyFreshSpriteInfoLocally(boundKey, res);
        if (typeof refresh === "function") await refresh(true);
      },
    });
  }

  function vnOpenSpriteCropper() {
    var actor = _getActiveRealActor();
    if (!actor || !actor.key) {
      U._notify("ℹ️ 当前暂无在场角色立绘可裁剪");
      return;
    }
    var curUrl = (actor.sprites && actor.sprites.slots && actor.sprites.slots.normal) || (actor.sprites && actor.sprites.sprite_url) || "";
    if (!curUrl) {
      U._notify("ℹ️ 该角色还没有立绘，正在为你打开多源选图画廊…");
      vnOpenSpriteCandidatePicker(actor.key);
      return;
    }
    var boundKey = actor.key;
    if (typeof openImageCropperModal === "function") {
      openImageCropperModal({
        kind: "sprite",
        target_key: boundKey,
        slot: "normal",
        image_url: curUrl,
        onApplied: async function (res) {
          _applyFreshSpriteInfoLocally(boundKey, res);
          if (typeof refresh === "function") await refresh(true);
        },
      });
    }
  }

  function vnOpenSceneCandidatePicker() {
    if (typeof DATA === "undefined" || !DATA.active_session) return;
    var st = DATA.active_session.state || {};
    var loc = String(st.location || "").trim() || "未知场景";
    var timeStr = String(st.time || "");
    if (typeof openMediaPickerModal !== "function") {
      vnCycleSceneBg();
      return;
    }
    var curBg = (VN.sceneCache[loc] && VN.sceneCache[loc].url) || "";
    openMediaPickerModal({
      kind: "scene",
      location: loc,
      time: timeStr,
      name: loc,
      current_url: curBg,
      onApplied: function (res) {
        if (res && res.url) {
          VN.sceneCache[loc] = { url: res.url, category: res.category || U._classifySceneCategory(loc), source: "custom" };
          U._applySceneBackground(loc, timeStr);
        }
      },
    });
  }

  async function vnCycleSceneBg() {
    if (typeof DATA === "undefined" || !DATA.active_session) return;
    var st = DATA.active_session.state || {};
    var loc = String(st.location || "").trim() || "未知场景";
    var timeStr = String(st.time || "");
    if (!VN.allowOnline) {
      U._notify("📴 当前已关闭联网寻图，请先开启或上传本地场景图");
      return;
    }
    var nextIdx = (VN.scenePickIndex[loc] || 0) + 1;
    VN.scenePickIndex[loc] = nextIdx;
    _setVnBusy("正在多图源检索「" + loc + "」的新场景背景…");
    try {
      var entry = await U._triggerSceneResolve(loc, timeStr, { force: true, pick_index: nextIdx });
      if (entry && entry.url) U._notify("✨ 场景背景已更换（" + loc + "）");
      else U._notify("⚠️ 暂未拉取到新背景，已保留当前氛围景");
    } finally {
      _setVnBusy("");
    }
  }

  function vnTriggerSceneUpload() {
    var inp = document.getElementById("vnSceneUploadInput");
    if (inp) inp.click();
  }

  async function vnHandleSceneUpload(fileList) {
    if (!fileList || !fileList.length || typeof DATA === "undefined" || !DATA.active_session) return;
    var st = DATA.active_session.state || {};
    var loc = String(st.location || "").trim() || "未知场景";
    var timeStr = String(st.time || "");
    try {
      var b64 = await fileToBase64(fileList[0]);
      var res = await api("/api/scenes/upload", { location: loc, filename: fileList[0].name, image_base64: b64 });
      if (!res || !res.url) throw new Error("上传响应无效");
      VN.sceneCache[loc] = { url: res.url, category: res.category || U._classifySceneCategory(loc), source: "custom" };
      U._applySceneBackground(loc, timeStr);
      U._notify("🖼️ 已将自定义背景绑定至「" + loc + "」！");
    } catch (e) {
      U._notify("❌ 上传背景失败：" + e.message);
    }
  }

  async function vnAutoFetchActiveSprite(explicitKey) {
    // Open interactive multi-source candidate gallery so player can pick & crop with zero blind guessing!
    vnOpenSpriteCandidatePicker(explicitKey);
  }

  async function vnCycleActiveSprite() {
    var actor = _getActiveRealActor();
    if (!actor || !actor.key) {
      U._notify("ℹ️ 当前暂无在场角色可换立绘（旁白无立绘）");
      return;
    }
    _setVnBusy("正在为「" + actor.name + "」切换候选立绘…");
    try {
      var res = await api("/api/sprites/cycle", {
        avatar_key: actor.key,
        name: actor.shortName || actor.name,
        description: actor.description || "",
        personality: actor.personality || "",
        role: actor.role || "",
      });
      if (!res.ok) throw new Error(res.error || "无更多候选");
      VN.cutoutCache = {};
      U._notify("🎲 已为「" + actor.name + "」更换立绘（来源：" + (res.source || "候选库") + "）");
      if (typeof refresh === "function") await refresh(true);
    } catch (e) {
      U._notify("⚠️ 换图失败：" + e.message);
    } finally {
      _setVnBusy("");
    }
  }

  function vnTriggerPackImport() {
    var actor = _getActiveRealActor();
    if (!actor || !actor.key) {
      U._notify("ℹ️ 当前暂无在场角色可绑定立绘包，请先翻到角色台词页");
      return;
    }
    var inp = document.getElementById("vnSpritePackInput");
    if (inp) inp.click();
  }

  async function vnHandlePackFiles(fileList) {
    var actor = _getActiveRealActor();
    if (!actor || !actor.key || !fileList || !fileList.length) return;
    try {
      if (fileList.length === 1 && fileList[0].name.toLowerCase().endsWith(".zip")) {
        var b64 = await fileToBase64(fileList[0]);
        var res = await api("/api/sprites/import_pack", { avatar_key: actor.key, zip_base64: b64 });
        U._notify("📦 已为「" + actor.name + "」导入立绘包：匹配 " + (res.imported_count || 0) + " 个情绪槽位！");
      } else {
        var arr = [];
        for (var i = 0; i < fileList.length; i++) {
          arr.push({ name: fileList[i].name, base64: await fileToBase64(fileList[i]) });
        }
        var res2 = await api("/api/sprites/import_pack", { avatar_key: actor.key, files: arr });
        U._notify("📦 已为「" + actor.name + "」导入 " + (res2.imported_count || 0) + " 张差分立绘！");
      }
      if (typeof refresh === "function") await refresh(true);
    } catch (e) {
      U._notify("❌ 导入立绘包失败：" + e.message);
    }
  }

  async function vnAutoPopulateAll() {
    _setVnBusy("正在并发检索全团角色立绘与当前场景背景，请稍候…");
    try {
      var res = await api("/api/visuals/auto_populate", { allow_online: VN.allowOnline });
      VN.sceneCache = {};
      VN.cutoutCache = {};
      VN.lastAppliedBgUrl = "";
      var nChars = (res.filled_characters || []).length;
      var nScenes = (res.scenes || []).filter(function (x) { return !!x.url; }).length;
      U._notify("✨ 全团配图完成：新增 " + nChars + " 位角色立绘，" + nScenes + " 张场景背景！");
      if (typeof refresh === "function") await refresh(true);
    } catch (e) {
      U._notify("❌ 全团配图失败：" + e.message);
    } finally {
      _setVnBusy("");
    }
  }

  async function vnPickChoice(idx, btnEl) {
    U._stopAutoPlay();
    if (typeof U._playPageFlipSfx === "function") U._playPageFlipSfx("choice");
    var apiMode = (typeof isDirectPlayMode === "function" && isDirectPlayMode()) || (typeof isApiMode === "function" && isApiMode());
    var allBtns = document.querySelectorAll("#vnChoicesOverlay .vn-choice-bar");
    for (var i = 0; i < allBtns.length; i++) {
      allBtns[i].disabled = true;
      allBtns[i].classList.remove("vn-choice-picked");
    }
    if (btnEl) {
      btnEl.classList.add("vn-choice-picked");
      var stSpan = btnEl.querySelector(".vn-choice-state");
      if (stSpan) stSpan.textContent = apiMode ? "⏳ 发送中…" : "✓ 已复制";
    }
    if (apiMode) {
      _setVnBusy("已选定行动，正在生成下一段剧情…");
    }
    try {
      if (apiMode && typeof sendApiChoice === "function") {
        await sendApiChoice(idx);
      } else if (typeof copyChoiceAction === "function") {
        await copyChoiceAction(idx);
        setTimeout(function () {
          for (var j = 0; j < allBtns.length; j++) allBtns[j].disabled = false;
        }, 700);
      }
    } catch (e) {
      for (var k = 0; k < allBtns.length; k++) allBtns[k].disabled = false;
      if (btnEl) btnEl.classList.remove("vn-choice-picked");
      U._notify("❌ 发送选项失败：" + (e.message || e));
    } finally {
      if (apiMode) _setVnBusy("");
    }
  }

  async function vnSendFreeAction(btnEl) {
    var inp = document.getElementById("vnFreeInput");
    var txt = inp ? inp.value.trim() : "";
    if (!txt) return U._notify("请先输入你的台词或行动");
    U._stopAutoPlay();
    if (typeof U._playPageFlipSfx === "function") U._playPageFlipSfx("choice");
    var apiMode = (typeof isDirectPlayMode === "function" && isDirectPlayMode()) || (typeof isApiMode === "function" && isApiMode());
    if (btnEl) {
      btnEl.disabled = true;
      btnEl.textContent = apiMode ? "⏳ 发送中…" : "✓ 已复制";
    }
    if (apiMode) _setVnBusy("正在发送自由行动，生成下一段剧情…");
    if (inp) inp.value = "";
    try {
      if (apiMode && typeof sendApiMessage === "function") {
        await sendApiMessage(txt, false);
      } else if (typeof _copyText === "function") {
        await _copyText(txt);
        U._notify("📋 已复制行动！切回 Antigravity 聊天框 Ctrl+V 回车即可继续～");
      }
    } finally {
      if (apiMode) _setVnBusy("");
      if (btnEl) {
        setTimeout(function () {
          btnEl.disabled = false;
          btnEl.textContent = apiMode ? "⚡ 发送" : "📋 复制";
        }, 650);
      }
    }
  }

  document.addEventListener("keydown", function (ev) {
    if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if (VN.mode !== "vn" || (typeof ACTIVE_TAB !== "undefined" && ACTIVE_TAB !== "stage")) return;
    if (document.querySelector(".modal.open, .modal-backdrop.open, .mp-modal.open, .av-modal.open")) return;
    var tag = ev.target && ev.target.tagName ? ev.target.tagName.toLowerCase() : "";
    if (tag === "input" || tag === "textarea" || tag === "select") return;
    if (ev.key === "Escape") {
      if (VN.backlogOpen) { vnToggleBacklog(false); return; }
      if (VN.uiHidden) { vnToggleUiHidden(); return; }
      if (VN.fullscreen) { vnToggleFullscreen(false); return; }
    } else if (ev.key === " " || ev.key === "Enter" || ev.key === "ArrowRight") {
      if (VN.typing && VN.typing.active) {
        ev.preventDefault();
        if (typeof U._finishTypewriter === "function") U._finishTypewriter();
        return;
      }
      if (VN.pageIndex < VN.pages.length - 1) {
        ev.preventDefault();
        vnNextPage();
      }
    } else if (ev.key === "ArrowLeft" || ev.key === "Backspace") {
      if (VN.pageIndex > 0) {
        ev.preventDefault();
        vnPrevPage();
      }
    } else if (ev.key === "h" || ev.key === "H") {
      vnToggleUiHidden();
    } else if (ev.key === "f" || ev.key === "F") {
      vnToggleFullscreen();
    }
  });

  window.vnHandleStageClick = vnHandleStageClick;
  window.vnHandleSpriteImgError = vnHandleSpriteImgError;
  window.vnToggleStageMenu = vnToggleStageMenu;
  window.vnCloseStageMenu = vnCloseStageMenu;
  window.vnOpenSpriteCandidatePicker = vnOpenSpriteCandidatePicker;
  window.vnOpenSpriteCropper = vnOpenSpriteCropper;
  window.vnOpenSceneCandidatePicker = vnOpenSceneCandidatePicker;
  window.vnHandleContextMenu = vnHandleContextMenu;
  window.vnHandleWheel = vnHandleWheel;
  window.vnNextPage = vnNextPage;
  window.vnPrevPage = vnPrevPage;
  window.vnToggleFullscreen = vnToggleFullscreen;
  window.vnToggleChoicesOverlay = vnToggleChoicesOverlay;
  window.vnToggleAutoPlay = vnToggleAutoPlay;
  window.vnToggleUiHidden = vnToggleUiHidden;
  window.vnToggleOnlineFetch = vnToggleOnlineFetch;
  window.vnToggleBacklog = vnToggleBacklog;
  window.vnQuickSave = vnQuickSave;
  window.vnQuickLoad = vnQuickLoad;
  window.vnCycleSceneBg = vnCycleSceneBg;
  window.vnTriggerSceneUpload = vnTriggerSceneUpload;
  window.vnHandleSceneUpload = vnHandleSceneUpload;
  window.vnAutoFetchActiveSprite = vnAutoFetchActiveSprite;
  window.vnCycleActiveSprite = vnCycleActiveSprite;
  window.vnTriggerPackImport = vnTriggerPackImport;
  window.vnHandlePackFiles = vnHandlePackFiles;
  window.vnAutoPopulateAll = vnAutoPopulateAll;
  window.vnPickChoice = vnPickChoice;
  window.vnSendFreeAction = vnSendFreeAction;
})();

(function () {
  "use strict";
  var U = window.__VN_INTERNAL;
  if (!U) return;
  var VN = U.VN;

  // ---- 1. Safe Native-Alpha Detection & Transparent Margin Auto-Trim (NEVER destructive-keyout opaque sprites!) ----
  function _requestSpriteCutout(rawUrl) {
    if (!rawUrl || VN.cutoutCache[rawUrl]) return;
    VN.cutoutCache[rawUrl] = { url: rawUrl, isCutout: false, pending: true };

    var img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = function () {
      try {
        var iw = img.naturalWidth || img.width;
        var ih = img.naturalHeight || img.height;
        if (!iw || !ih) {
          VN.cutoutCache[rawUrl] = { url: rawUrl, isCutout: false, pending: false };
          return;
        }
        var scale = Math.min(1, 900 / Math.max(iw, ih));
        var w = Math.max(2, Math.round(iw * scale));
        var h = Math.max(2, Math.round(ih * scale));
        var cvs = document.createElement("canvas");
        cvs.width = w;
        cvs.height = h;
        var ctx = cvs.getContext("2d", { willReadFrequently: true });
        ctx.drawImage(img, 0, 0, w, h);
        var idata = ctx.getImageData(0, 0, w, h);
        var d = idata.data;

        function pxIdx(x, y) { return (y * w + x) * 4; }
        var corners = [
          pxIdx(1, 1), pxIdx(w - 2, 1), pxIdx(1, h - 2), pxIdx(w - 2, h - 2),
          pxIdx(Math.floor(w / 2), 1),
        ];
        var alphaCorners = 0;
        for (var ci = 0; ci < corners.length; ci++) {
          if (d[corners[ci] + 3] < 24) alphaCorners += 1;
        }

        // Only treat images with genuine native alpha transparency as cutouts;
        // Opaque sprites keep their full original artwork untouched (blended softly on stage).
        if (alphaCorners >= 2) {
          var minX = w, minY = h, maxX = 0, maxY = 0;
          for (var ty = 0; ty < h; ty++) {
            for (var tx = 0; tx < w; tx++) {
              if (d[(ty * w + tx) * 4 + 3] > 28) {
                if (tx < minX) minX = tx;
                if (tx > maxX) maxX = tx;
                if (ty < minY) minY = ty;
                if (ty > maxY) maxY = ty;
              }
            }
          }
          var outUrl = rawUrl;
          if (maxX > minX + 16 && maxY > minY + 16 && (minX > w * 0.06 || maxX < w * 0.94 || minY > h * 0.06)) {
            var padX = Math.round((maxX - minX) * 0.04);
            var padTop = Math.round((maxY - minY) * 0.03);
            var bx = Math.max(0, minX - padX);
            var by = Math.max(0, minY - padTop);
            var bw = Math.min(w - bx, (maxX - minX + 1) + padX * 2);
            var bh = Math.min(h - by, (maxY - minY + 1) + padTop);
            var outCvs = document.createElement("canvas");
            outCvs.width = bw;
            outCvs.height = bh;
            outCvs.getContext("2d").drawImage(cvs, bx, by, bw, bh, 0, 0, bw, bh);
            outUrl = outCvs.toDataURL("image/png");
          }
          VN.cutoutCache[rawUrl] = { url: outUrl, isCutout: true, pending: false };
        } else {
          VN.cutoutCache[rawUrl] = { url: rawUrl, isCutout: false, pending: false };
        }
        if (VN.mode === "vn") U._renderVnView({ skipTyping: true });
      } catch (e) {
        VN.cutoutCache[rawUrl] = { url: rawUrl, isCutout: false, pending: false };
      }
    };
    img.onerror = function () {
      VN.cutoutCache[rawUrl] = { url: rawUrl, isCutout: false, pending: false };
    };
    img.src = rawUrl;
  }

  // ---- 2. Commercial Galgame Voice Cue Engine (Dialogue Interjections + Formant Synth) ----
  function _hashName(str) {
    var h = 2166136261;
    var s = String(str || "");
    for (var i = 0; i < s.length; i++) {
      h ^= s.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return Math.abs(h);
  }

  function _getAudioCtx() {
    try {
      var AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      if (!VN._ac) VN._ac = new AC();
      if (VN._ac.state === "suspended") VN._ac.resume();
      return VN._ac;
    } catch (e) {
      return null;
    }
  }

  function _resolveActorVoiceProfile(actor, fallbackName) {
    var name = String((actor && (actor.shortName || actor.name)) || fallbackName || "").trim();
    var nameLow = name.toLowerCase();
    var role = String((actor && actor.role) || "");
    var app = String((actor && actor.appearance) || "");
    var summary = String((actor && (actor.summary || actor.description)) || "");
    var personality = String((actor && actor.personality) || "");
    var explicit = String((actor && actor.gender) || "").trim().toLowerCase();

    var gender = "";
    // L0: Explicit gender field if present
    if (explicit === "male" || explicit === "m" || explicit === "男" || explicit === "男性") gender = "male";
    else if (explicit === "female" || explicit === "f" || explicit === "女" || explicit === "女性") gender = "female";

    // L1: Exact / own-name match against known anime/game characters (NEVER search summary/attitude to avoid mentioning other characters!)
    if (!gender && name) {
      var exactFem = /^(?:w|陈|红|年|夕|令|黍|锏|林|黑|煌|星熊)$/;
      var exactMale = /^(?:阿|孑|刃|魈|ace|博士|doctor)$/;
      var knownFemSub = /阿米娅|凯尔希|杜宾|临光|斯卡蒂|德克萨斯|能天使|拉普兰德|诗怀雅|铃兰|闪灵|夜莺|泥岩|耀骑士|流萤|三月七|黑塔|银狼|卡芙卡|阮梅|知更鸟|黄泉|停云|胡桃|芙宁娜|雷电将军|纳西妲|甘雨|刻晴|神里绫华|空崎日奈|日奈|砂狼白子|白子|阿露|优香|星野|未花|爱丽丝|睦月|和纱|玛丽|妃咲|小雪|维什戴尔|史尔特尔|艾雅法拉|白面鸮|幽灵鲨|莫斯提马|缪尔赛思|歌蕾蒂娅|安洁莉娜|迷迭香|刻俄柏|推进之王|陈晖洁/;
      var knownMaleSub = /银灰|棘刺|傀影|玛恩纳|重岳|逻各斯|乌尔比安|异客|流明|黑键|灵知|老鲤|白铁|送葬人|止颂|赫德雷|讯使|月见夜|拜松|谜图|暮落|断崖|见行者|炎客|哈洛德|锡人|莱辛|龙舌兰|莱恩哈特|赫拉格|极境|水月|乌有|慑砂|贾维|伊桑|隐现|钟离|丹恒|景元|砂金|星期日|温迪|本尼|杰克|汤姆|迈克|大卫|约翰|亚历克斯|保罗|凯文|彼得|路易|查理|埃里克|维克多|亚瑟/;
      if (exactMale.test(nameLow) || knownMaleSub.test(name)) gender = "male";
      else if (exactFem.test(nameLow) || knownFemSub.test(name)) gender = "female";
    }

    // L2: Kinship & explicit role titles on name + role (high precision; immune to third-party names/pronouns)
    if (!gender) {
      var nr = name + " " + role;
      var kinFem = /之母|母亲|妈妈|母$|二姨|阿姨|姑姑|婆婆|奶奶|之女|女儿|之姐|姐姐|之妹|妹妹|妻子|女友|未婚妻|夫人|太太|闺蜜|娘亲|母后|太后|皇后|贵妃/.test(nr);
      var kinMale = /之父|父亲|爸爸|父$|叔叔|伯伯|大伯|爷爷|老爷子|老头|老翁|舅舅|之子|儿子|之孙|孙子|之兄|兄长|哥哥|弟弟|丈夫|男友|未婚夫|先生|姑爷|夫君|公子|少爷/.test(nr);
      if (kinFem && !kinMale) gender = "female";
      else if (kinMale && !kinFem) gender = "male";
      else {
        var roleFem = /女性|女生|女歌手|女演员|女警|女军官|女法官|女剑圣|女医生|女教授|女仆|女佣|少女|萝莉|御姐|女神|班花|校花|学姐|学妹|师姐|师妹|大小姐|小姐|女士|公主|女王|圣女|修女|巫女|魔女|仙子|女主|女配|舞女|歌女|千金|名媛|影后|天后/.test(nr);
        var roleMale = /男性|男生|少年|青年男|大叔|老者|老大|老二|老三|老四|兄弟|哥们|死党|高富帅|帅哥|硬汉|武生|小生|影帝|男歌手|男演员|男主|男配|学长|师兄|师弟|王子|王爷|皇帝|国王|教父|执事|绅士|牧师|和尚|道士|将军|统帅|汉子|大汉|侦察兵|巡逻兵|武装分子|士兵|卫兵|保安|保镖|老人/.test(nr);
        if (roleFem && !roleMale) gender = "female";
        else if (roleMale && !roleFem) gender = "male";
      }
    }

    // L3: Appearance keywords (no pronouns)
    if (!gender && app) {
      var appFem = /长发|马尾|双马尾|丸子头|麻花辫|短裙|连衣裙|百褶裙|长裙|旗袍|礼服|高跟鞋|丝袜|黑丝|白丝|吊带|抹胸|露肩|娇小|窈窕|红唇|美艳|妩媚|清纯|秀丽|佳人|美人|俏丽|素颜|瓜子脸|裙摆|裙子|女装/.test(app);
      var appMale = /胡须|胡茬|胡子|寸头|板寸|喉结|宽肩|魁梧|健硕|硬朗|阳刚|英俊|俊朗|浓眉大眼|虎背熊腰|平头|男性特征|中年男|青年男/.test(app);
      if (appFem && !appMale) gender = "female";
      else if (appMale && !appFem) gender = "male";
    }

    // L4: Subject-position pronouns in summary only (excludes object positions like "对他/向他/帮他")
    if (!gender && summary) {
      var subjFem = (summary.match(/(?:^|[，,。！？；\n\s])她(?![们的])/g) || []).length;
      var subjMale = (summary.match(/(?:^|[，,。！？；\n\s])他(?![们的])/g) || []).length;
      if (subjFem > subjMale) gender = "female";
      else if (subjMale > subjFem) gender = "male";
    }

    // L5: Gentle Chinese given-name heuristic for 2-3 char personal names with no metadata clues
    if (!gender && /^[\u4e00-\u9fa5]{2,3}$/.test(name) && !/老师|老板|会长|校长|主任|医生|警官|队长|侦察|武装|士兵/.test(name)) {
      var given = name.slice(1);
      if (/伯$/.test(given)) {
        gender = "male";
      } else {
        var nf = (given.match(/[妍敏娴婉秀玉芝茹欣慧莹琳雪兰雅娜丽芳娟霞静洁婷蕾薇茜莉珊瑶琪雯婧璐菲萌萱彤怡媚媛娇嫣馨蓉萍燕梅莲翠凤莺]/g) || []).length;
        var nm = (given.match(/[威宏宁敬民国安荣宇川伯军刚强伟涛杰磊鹏超勇斌峰凯翔浩博轩哲泽铭锐龙虎雄豪辉建志成昌德福禄寿庆祥瑞]/g) || []).length;
        if (nm > nf) gender = "male";
        else if (nf > nm) gender = "female";
      }
    }

    var isMale = gender === "male";
    var styleBlob = name + " " + role + " " + personality + " " + app;
    var archetype = "gentle_f";
    if (isMale) {
      var isCalmM = /沉稳|大叔|长辈|老|会长|老板|校长|教授|导演|领导|先生|将军|教官|冷静|严肃|稳重|父|银灰|钟离|景元/.test(styleBlob);
      archetype = isCalmM ? "calm_m" : "youth_m";
    } else {
      var isCoolF = /冷静|严肃|冷峻|高冷|御姐|教官|医生|医疗|指挥|警官|审视|冰冷|理性|骑士|总监|经纪人|总裁|凯尔希|杜宾|临光|德克萨斯|黄泉|卡芙卡|雷电将军|银狼/.test(styleBlob);
      var isSweetF = /元气|活泼|开朗|俏皮|可爱|天真|萝莉|少女|学妹|兔耳|猫耳|兽耳|卡特斯|阿米娅|能天使|三月七|胡桃|芙宁娜|铃兰|可莉|纳西妲/.test(styleBlob);
      if (isCoolF) archetype = "cool_f";
      else if (isSweetF) archetype = "sweet_f";
      else archetype = "gentle_f";
    }
    var seed = _hashName(name || archetype);
    return {
      name: name,
      gender: isMale ? "male" : "female",
      archetype: archetype,
      seed: seed,
      pitchOffset: ((seed % 11) - 5) * 0.014,
    };
  }

  function _pickHighQualityVoice(profile) {
    try {
      if (!window.speechSynthesis || !window.speechSynthesis.getVoices) return null;
      var voices = window.speechSynthesis.getVoices() || [];
      var zh = voices.filter(function (v) { return /zh|cmn|chinese/i.test(v.lang || ""); });
      if (!zh.length) return null;

      // Reject robotic legacy Windows SAPI5 voices (e.g. Microsoft Kangkang / Huihui Desktop)
      var maleRe = /kangkang|yunxi|yunjian|yunyang|yunfeng|yunze|danny|george|david|mark|male|男/i;
      var femRe = /xiaoxiao|xiaoyi|xiaoshuang|xiaohan|xiaomo|xiaoxuan|xiaorui|xiaochen|hsiaochen|hsiaoyu|tingting|meijia|sinji|female|女|google\s*普通话/i;
      var neuralRe = /natural|online|google|xiaoxiao|xiaoyi|xiaoshuang|xiaohan|xiaomo|yunxi|yunjian|yunyang|tingting|meijia/i;

      var candidates = zh.filter(function (v) {
        var vn = String(v.name || "");
        if (!neuralRe.test(vn)) return false;
        if (profile.gender === "female") {
          return !maleRe.test(vn) && femRe.test(vn);
        }
        return maleRe.test(vn) && !femRe.test(vn);
      });
      if (!candidates.length) return null;

      // Pick archetype-specific voice if multiple neural voices exist (e.g. Edge Online)
      var pref = null;
      if (profile.archetype === "cool_f") pref = /xiaohan|xiaoxuan|xiaorui|xiaomo|hsiaochen|xiaoxiao/i;
      else if (profile.archetype === "sweet_f") pref = /xiaoyi|xiaoshuang|xiaoxiao|hsiaoyu/i;
      else if (profile.archetype === "gentle_f") pref = /xiaoxiao|xiaomo|tingting|meijia|google/i;
      else if (profile.archetype === "calm_m") pref = /yunyang|yunjian|yunze|yunfeng/i;
      else pref = /yunxi|yunjian/i;

      return candidates.find(function (v) { return pref.test(v.name || ""); }) || candidates[0];
    } catch (e) {
      return null;
    }
  }

  function _pickCueInterjection(profile, mood, text) {
    var s = String(text || "").trim();
    var isQuestion = /[？?]\s*[”」』]?$/.test(s);
    var isExclaim = /[！!]\s*[”」』]?$/.test(s);
    var isEllipsis = /^[“「『]?\.{2,}|^[“「『]?…/.test(s);

    var bank = {
      cool_f: {
        normal: ["嗯。", "听着。", "……"],
        serious: ["嗯。", "明白。", "注意。"],
        happy: ["呵。", "不错。"],
        smug: ["呵。", "果然。"],
        shy: ["咳……", "……"],
        angry: ["够了。", "啧。"],
        sad: ["……唉。", "嗯……"],
        surprised: ["嗯？", "什么？"],
      },
      sweet_f: {
        normal: ["嗯！", "那个……", "好呀！"],
        serious: ["嗯！", "明白了！"],
        happy: ["诶嘿！", "好呀！", "太好啦！"],
        smug: ["哼哼～", "看吧！"],
        shy: ["唔……", "那个……"],
        angry: ["哼！", "真是的！"],
        sad: ["呜……", "唉……"],
        surprised: ["咦？！", "哇！", "诶？"],
      },
      gentle_f: {
        normal: ["嗯。", "那么……", "是的。"],
        serious: ["嗯。", "请稍等。"],
        happy: ["呵呵。", "真好呢。"],
        smug: ["呵呵。", "果然呢。"],
        shy: ["真是的……", "唔……"],
        angry: ["可不行哦。", "停下。"],
        sad: ["唉……", "抱歉……"],
        surprised: ["哎呀？", "咦？"],
      },
      calm_m: {
        normal: ["嗯。", "听好。"],
        serious: ["嗯。", "确实。"],
        happy: ["呵。", "不错。"],
        smug: ["呵。", "有意思。"],
        shy: ["咳……", "嗯。"],
        angry: ["哼。", "够了。"],
        sad: ["……唉。", "遗憾。"],
        surprised: ["哦？", "什么？"],
      },
      youth_m: {
        normal: ["嗯。", "喂。"],
        serious: ["好。", "明白。"],
        happy: ["哈哈。", "不错！"],
        smug: ["呵。", "当然。"],
        shy: ["唔……", "那个……"],
        angry: ["啧！", "喂！"],
        sad: ["唉……", "抱歉。"],
        surprised: ["什么？！", "诶？"],
      },
    };

    var table = bank[profile.archetype] || bank.gentle_f;
    var key = mood || "normal";
    if (key === "normal") {
      if (isQuestion) key = "surprised";
      else if (isEllipsis) key = "sad";
      else if (isExclaim) key = "happy";
    }
    var pool = table[key] || table.normal;
    var idx = Math.floor(Math.random() * pool.length);
    return pool[idx];
  }

  // Scheme A1 + Scheme B: Optional downloaded/custom real audio voice pack + crisp classic Galgame page SFX (NO robotic buzz synth!)
  VN.voiceManifest = null;
  VN._voiceManifestLoaded = false;
  VN._activeCueAudio = null;

  function _loadVoicePackManifestOnce() {
    if (VN._voiceManifestLoaded) return;
    VN._voiceManifestLoaded = true;
    fetch("/api/voice_pack/status")
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (data && data.ok) {
          VN.voiceManifest = data;
          if (VN.mode === "vn") U._renderVnView({ skipTyping: true });
        }
      })
      .catch(function () {});
  }

  function vnSyncVoicePackManifest(manifest) {
    VN.voiceManifest = manifest || null;
    VN._voiceManifestLoaded = true;
    VN._sessionVoiceMap = {};
    VN._sessionVoiceSig = "";
    if (VN.mode === "vn") U._renderVnView({ skipTyping: true });
  }

  function _stopActiveCueAudio() {
    if (VN._cueFadeTimer) {
      clearInterval(VN._cueFadeTimer);
      VN._cueFadeTimer = null;
    }
    if (VN._cueStopTimer) {
      clearTimeout(VN._cueStopTimer);
      VN._cueStopTimer = null;
    }
    if (VN._activeCueAudio) {
      try { VN._activeCueAudio.pause(); } catch (_) {}
      VN._activeCueAudio = null;
    }
  }

  function _findOnlineMeta(m, actorKey) {
    if (!m || !Array.isArray(m.online_actor_meta) || !actorKey) return null;
    for (var i = 0; i < m.online_actor_meta.length; i++) {
      if (m.online_actor_meta[i] && m.online_actor_meta[i].key === actorKey) return m.online_actor_meta[i];
    }
    return null;
  }

  function _resolveVoiceSelection(profile) {
    var m = VN.voiceManifest;
    var wantGender = profile.gender === "male" ? "male" : "female";
    if (!m || (!m.installed && !m.online_ready)) {
      return { hasVoiceLib: false, bucket: null, actorKey: "", actorName: "", gender: wantGender, source: "", isBound: false };
    }
    var name = String(profile.name || "").trim();
    var nameLow = name.toLowerCase();
    var localActors = m.actors || {};
    var onlineActors = m.online_actors || {};
    var localKeys = Object.keys(localActors);
    var onlineKeys = Object.keys(onlineActors);

    // 0) Explicit user voice actor binding (persisted in voice_pack.json)
    if (name && m.actor_bindings && m.actor_bindings[name]) {
      var boundKey = String(m.actor_bindings[name]);
      var bBucket = localActors[boundKey] || onlineActors[boundKey] || null;
      if (bBucket) {
        var bm = _findOnlineMeta(m, boundKey);
        return {
          hasVoiceLib: true,
          bucket: bBucket,
          actorKey: boundKey,
          actorName: bm ? bm.name : boundKey.replace(/^(?:ba|ak):/, ""),
          gender: (bm && bm.gender) ? bm.gender : wantGender,
          source: bm ? bm.source : "local",
          isBound: true,
        };
      }
    }

    function _matchInMap(actorMap, keys, checkGender) {
      if (!name || !keys.length) return null;
      if (actorMap[name]) return { key: name, bucket: actorMap[name] };
      if (actorMap[nameLow]) return { key: nameLow, bucket: actorMap[nameLow] };
      if (m.actor_aliases) {
        // Pass 1: exact alias match (safe for 1-char names like "W", "陈", "红")
        for (var aIdx = 0; aIdx < keys.length; aIdx++) {
          var ak = keys[aIdx];
          var aliases = m.actor_aliases[ak] || [];
          for (var alIdx = 0; alIdx < aliases.length; alIdx++) {
            var al = String(aliases[alIdx] || "").trim().toLowerCase();
            if (al && al === nameLow) return { key: ak, bucket: actorMap[ak] };
          }
        }
        // Pass 2: character name contains a multi-char alias (>=2 chars), NEVER reverse-substring (al.indexOf(nameLow))!
        for (var aIdx2 = 0; aIdx2 < keys.length; aIdx2++) {
          var ak2 = keys[aIdx2];
          if (checkGender) {
            var mm2 = _findOnlineMeta(m, ak2);
            if (mm2 && mm2.gender && mm2.gender !== wantGender) continue;
          }
          var aliases2 = m.actor_aliases[ak2] || [];
          for (var alIdx2 = 0; alIdx2 < aliases2.length; alIdx2++) {
            var al2 = String(aliases2[alIdx2] || "").trim().toLowerCase();
            if (al2.length >= 2 && nameLow.indexOf(al2) !== -1) {
              return { key: ak2, bucket: actorMap[ak2] };
            }
          }
        }
      }
      for (var i = 0; i < keys.length; i++) {
        var kl = keys[i].toLowerCase().replace(/^(?:ba|ak):/, "");
        if (kl.length >= 3 && (nameLow === kl || nameLow.indexOf(kl) !== -1)) {
          if (checkGender) {
            var mmk = _findOnlineMeta(m, keys[i]);
            if (mmk && mmk.gender && mmk.gender !== wantGender) continue;
          }
          return { key: keys[i], bucket: actorMap[keys[i]] };
        }
      }
      return null;
    }

    // 1) Direct name / alias match
    var hitLocal = _matchInMap(localActors, localKeys, false);
    if (hitLocal) {
      return { hasVoiceLib: true, bucket: hitLocal.bucket, actorKey: hitLocal.key, actorName: hitLocal.key, gender: wantGender, source: "local", isBound: false };
    }
    var hitOnline = _matchInMap(onlineActors, onlineKeys, true);
    if (hitOnline) {
      var om = _findOnlineMeta(m, hitOnline.key);
      return {
        hasVoiceLib: true,
        bucket: hitOnline.bucket,
        actorKey: hitOnline.key,
        actorName: om ? om.name : hitOnline.key,
        gender: (om && om.gender) ? om.gender : wantGender,
        source: om ? om.source : "online",
        isBound: false,
      };
    }

    // 2) Local archetype bucket fallback (if user installed archetypes/)
    if (m.archetypes && m.archetypes[profile.archetype]) {
      return { hasVoiceLib: true, bucket: m.archetypes[profile.archetype], actorKey: profile.archetype, actorName: profile.archetype, gender: wantGender, source: "local", isBound: false };
    }

    // 3) Session-scoped collision-free online triple library assignment (strict same-gender!)
    if (Array.isArray(m.online_actor_meta) && m.online_actor_meta.length) {
      var activeSess = (typeof DATA !== "undefined" && DATA && DATA.active_session) || (window.S && window.S.active_session) || null;
      var sessId = (activeSess && activeSess.id) || "global";
      var sig = sessId + "|" + m.online_actor_meta.length + "|" + JSON.stringify(m.actor_bindings || {});
      if (VN._sessionVoiceSig !== sig) {
        VN._sessionVoiceSig = sig;
        VN._sessionVoiceMap = {};
      }
      var mapKey = name || ("anon_" + profile.archetype + "_" + profile.seed);
      var assigned = VN._sessionVoiceMap[mapKey];
      var assignedMeta = assigned ? _findOnlineMeta(m, assigned) : null;
      if (assigned && onlineActors[assigned] && (!assignedMeta || assignedMeta.gender === wantGender)) {
        return {
          hasVoiceLib: true,
          bucket: onlineActors[assigned],
          actorKey: assigned,
          actorName: assignedMeta ? assignedMeta.name : assigned,
          gender: (assignedMeta && assignedMeta.gender) ? assignedMeta.gender : wantGender,
          source: assignedMeta ? assignedMeta.source : "online",
          isBound: false,
        };
      }

      var usedKeys = {};
      if (m.actor_bindings) {
        Object.keys(m.actor_bindings).forEach(function (k) { usedKeys[m.actor_bindings[k]] = true; });
      }
      Object.keys(VN._sessionVoiceMap).forEach(function (k) { usedKeys[VN._sessionVoiceMap[k]] = true; });

      var genderPool = m.online_actor_meta.filter(function (item) {
        return item && item.gender === wantGender && onlineActors[item.key];
      });
      var archUnused = genderPool.filter(function (item) {
        return item.archetype === profile.archetype && !usedKeys[item.key];
      });
      var genderUnused = genderPool.filter(function (item) {
        return !usedKeys[item.key];
      });
      var chosenPool = archUnused.length
        ? archUnused
        : (genderUnused.length ? genderUnused : (genderPool.length ? genderPool : m.online_actor_meta));
      if (chosenPool.length) {
        var seed = Math.abs(Number(profile.seed || 0));
        var pickedMeta = chosenPool[seed % chosenPool.length];
        if (pickedMeta && onlineActors[pickedMeta.key]) {
          VN._sessionVoiceMap[mapKey] = pickedMeta.key;
          return {
            hasVoiceLib: true,
            bucket: onlineActors[pickedMeta.key],
            actorKey: pickedMeta.key,
            actorName: pickedMeta.name || pickedMeta.key,
            gender: pickedMeta.gender || wantGender,
            source: pickedMeta.source || "online",
            isBound: false,
          };
        }
      }
    }

    // 4) Local mounted folder deterministic fallback
    if (localKeys.length) {
      var hashSeed = Math.abs(Number(profile.seed || 0));
      var assignedKey = localKeys[hashSeed % localKeys.length];
      return { hasVoiceLib: true, bucket: localActors[assignedKey] || null, actorKey: assignedKey, actorName: assignedKey, gender: wantGender, source: "local", isBound: false };
    }

    return { hasVoiceLib: false, bucket: null, actorKey: "", actorName: "", gender: wantGender, source: "", isBound: false };
  }

  function _pickInstalledVoiceClip(profile, mood) {
    var sel = _resolveVoiceSelection(profile);
    var bucket = sel && sel.bucket;
    if (!bucket) return "";
    var mKey = mood || "normal";
    var list = (bucket[mKey] && bucket[mKey].length) ? bucket[mKey] : (bucket.normal || []);
    if (!list.length) {
      var anyKeys = Object.keys(bucket);
      for (var j = 0; j < anyKeys.length; j++) {
        if (bucket[anyKeys[j]] && bucket[anyKeys[j]].length) {
          list = bucket[anyKeys[j]];
          break;
        }
      }
    }
    if (!list.length) return "";
    return list[Math.floor(Math.random() * list.length)];
  }

  function _describeSpeakerVoice(actor, fallbackName) {
    var profile = _resolveActorVoiceProfile(actor, fallbackName);
    var sel = _resolveVoiceSelection(profile);
    return {
      charName: profile.name || fallbackName || "",
      hasVoiceLib: !!(sel && sel.hasVoiceLib),
      actorKey: (sel && sel.actorKey) || "",
      actorName: (sel && sel.actorName) || "",
      gender: (sel && sel.gender) || profile.gender,
      archetype: profile.archetype,
      source: (sel && sel.source) || "",
      isBound: !!(sel && sel.isBound),
    };
  }

  function _findRosterActorByCharName(charName) {
    var q = String(charName || "").trim();
    if (!q) return null;
    for (var i = 0; i < VN.currentRoster.length; i++) {
      var a = VN.currentRoster[i];
      if (a && (a.shortName === q || a.name === q)) return a;
    }
    var activeSess = (typeof DATA !== "undefined" && DATA && DATA.active_session) || (window.S && window.S.active_session) || null;
    var ents = (activeSess && activeSess.entities) || [];
    for (var j = 0; j < ents.length; j++) {
      var e = ents[j];
      if (e && String(e.name || "").trim() === q) {
        return {
          name: e.name,
          shortName: e.name,
          role: e.role || "",
          gender: e.gender || "",
          appearance: e.appearance || "",
          summary: e.summary || "",
          description: e.summary || e.appearance || "",
          personality: e.attitude || "",
        };
      }
    }
    return null;
  }

  function _playClipUrlQuick(url) {
    if (!url) return;
    try {
      _stopActiveCueAudio();
      var audio = new Audio(url);
      audio.volume = 0.85;
      VN._activeCueAudio = audio;
      var maxSec = Number((VN.voiceManifest && VN.voiceManifest.clip_max_sec != null) ? VN.voiceManifest.clip_max_sec : 2.0);
      if (maxSec > 0.3) {
        var fadeMs = 240;
        var holdMs = Math.max(250, Math.round(maxSec * 1000) - fadeMs);
        VN._cueStopTimer = setTimeout(function () {
          if (VN._activeCueAudio !== audio) return;
          var step = 0;
          var steps = 8;
          var startVol = audio.volume;
          VN._cueFadeTimer = setInterval(function () {
            step += 1;
            if (VN._activeCueAudio !== audio || step >= steps) {
              _stopActiveCueAudio();
              return;
            }
            try { audio.volume = Math.max(0.01, startVol * (1 - step / steps)); } catch (_) {}
          }, Math.round(fadeMs / steps));
        }, holdMs);
      }
      audio.onended = function () {
        if (VN._activeCueAudio === audio) _stopActiveCueAudio();
      };
      audio.play().catch(function () {});
    } catch (_) {}
  }

  VN._rerollSeen = {};

  async function vnRerollSpeakerVoice(charName, flipGender, optForceGender) {
    var cn = String(charName || "").trim();
    if (!cn) {
      var curPage = VN.pages[VN.pageIndex];
      if (curPage && curPage.speakerLabel) cn = String(curPage.speakerLabel).trim();
    }
    if (!cn) { U._notify("当前暂无可换声的角色"); return null; }

    var m = VN.voiceManifest;
    if (!m || (!m.online_ready && !m.installed)) {
      try {
        var fetched = await fetch("/api/voice_pack/status").then(function (r) { return r.json(); });
        if (fetched && fetched.ok) {
          VN.voiceManifest = fetched;
          m = fetched;
        }
      } catch (_) {}
    }
    if (!m || !Array.isArray(m.online_actor_meta) || !m.online_actor_meta.length) {
      U._notify("请先在「🎧 剧场语音库」中开启至少一个语音库");
      return null;
    }

    var actorObj = _findRosterActorByCharName(cn);
    var curInfo = _describeSpeakerVoice(actorObj, cn);
    var targetGender = optForceGender
      ? (optForceGender === "male" ? "male" : "female")
      : (flipGender ? (curInfo.gender === "male" ? "female" : "male") : curInfo.gender);

    var onlineActors = m.online_actors || {};
    var genderPool = m.online_actor_meta.filter(function (item) {
      return item && item.gender === targetGender && onlineActors[item.key];
    });
    if (!genderPool.length) {
      U._notify(targetGender === "male" ? "方舟男声库当前未开启，请在语音库中勾选开启" : "女声库当前未开启，请在语音库中勾选开启");
      return null;
    }

    var usedByOthers = {};
    if (m.actor_bindings) {
      Object.keys(m.actor_bindings).forEach(function (k) {
        if (k !== cn) usedByOthers[m.actor_bindings[k]] = true;
      });
    }
    if (VN._sessionVoiceMap) {
      Object.keys(VN._sessionVoiceMap).forEach(function (k) {
        if (k !== cn) usedByOthers[VN._sessionVoiceMap[k]] = true;
      });
    }

    var seenMap = VN._rerollSeen[cn] || {};
    if (curInfo.actorKey) seenMap[curInfo.actorKey] = true;

    var freshPool = genderPool.filter(function (x) {
      return x.key !== curInfo.actorKey && !usedByOthers[x.key] && !seenMap[x.key];
    });
    if (!freshPool.length) {
      seenMap = {};
      if (curInfo.actorKey) seenMap[curInfo.actorKey] = true;
      freshPool = genderPool.filter(function (x) { return x.key !== curInfo.actorKey && !usedByOthers[x.key]; });
    }
    if (!freshPool.length) {
      freshPool = genderPool.filter(function (x) { return x.key !== curInfo.actorKey; });
    }
    if (!freshPool.length) freshPool = genderPool;

    var picked = freshPool[Math.floor(Math.random() * freshPool.length)];
    seenMap[picked.key] = true;
    VN._rerollSeen[cn] = seenMap;

    // Persist binding to backend so player's favorite voice stays locked across reloads
    try {
      var r = await fetch("/api/voice_pack/bind", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ character_name: cn, actor_key: picked.key }),
      });
      var nextM = await r.json();
      if (nextM && nextM.ok) {
        VN.voiceManifest = nextM;
        VN._voiceManifestLoaded = true;
      }
    } catch (_) {
      m.actor_bindings = m.actor_bindings || {};
      m.actor_bindings[cn] = picked.key;
    }
    if (!VN._sessionVoiceMap) VN._sessionVoiceMap = {};
    VN._sessionVoiceMap[cn] = picked.key;

    // Play immediate sample of the new voice actor
    var curPageObj = VN.pages[VN.pageIndex];
    var moodNow = (curPageObj && curPageObj.mood) || "normal";
    var nextBucket = (VN.voiceManifest && VN.voiceManifest.online_actors && VN.voiceManifest.online_actors[picked.key]) || onlineActors[picked.key];
    if (nextBucket) {
      var clipList = (nextBucket[moodNow] && nextBucket[moodNow].length) ? nextBucket[moodNow] : (nextBucket.normal || []);
      if (clipList.length) {
        _playClipUrlQuick(clipList[Math.floor(Math.random() * clipList.length)]);
      }
    }

    if (VN.mode === "vn") U._renderVnView({ skipTyping: true });
    var srcIcon = picked.gender === "male" ? "🗡️" : (picked.source === "ak" ? "⚔️" : "🌸");
    var verb = flipGender ? (targetGender === "male" ? "已切为男声" : "已切为女声") : "已随机换声";
    U._notify("🎲 「" + cn + "」" + verb + "：" + srcIcon + " " + picked.name + (picked.style ? ("（" + picked.style + "）") : ""));
    return picked;
  }

  function vnReplayCurrentVoice() {
    var page = VN.pages[VN.pageIndex];
    if (!page || page.kind !== "dialogue" || page.isProtagonist) return;
    _playDialoguePageAudio(page, true);
  }

  function _playPageFlipSfx(kind) {
    if (VN.voiceMode === "off") return;
    var ac = _getAudioCtx();
    if (!ac) return;
    try {
      var now = ac.currentTime;
      var osc = ac.createOscillator();
      var g = ac.createGain();
      osc.type = "triangle";
      var f1 = kind === "choice" ? 660 : (kind === "system" ? 820 : 520);
      var f2 = kind === "choice" ? 990 : (kind === "system" ? 1040 : 410);
      osc.frequency.setValueAtTime(f1, now);
      osc.frequency.exponentialRampToValueAtTime(f2, now + 0.055);
      g.gain.setValueAtTime(0.0008, now);
      g.gain.linearRampToValueAtTime(kind === "choice" ? 0.052 : 0.024, now + 0.008);
      g.gain.exponentialRampToValueAtTime(0.0008, now + 0.065);
      osc.connect(g);
      g.connect(ac.destination);
      osc.start(now);
      osc.stop(now + 0.075);
    } catch (e) {}
  }

  function _playActorCueVoice(actor, mood, text, fallbackName, forcePlay) {
    if (VN.voiceMode === "off") return;
    _loadVoicePackManifestOnce();
    var profile = _resolveActorVoiceProfile(actor, fallbackName);

    // If full-floor TTS auto-read is active, don't collide with it
    if (!forcePlay && typeof isTtsAutoReadEnabled === "function" && isTtsAutoReadEnabled()) {
      return;
    }

    // 1) Universal local/mounted voice pack (BA / Arknights / Genshin / custom folder or ZIP)
    var clipUrl = _pickInstalledVoiceClip(profile, mood);
    if (clipUrl) {
      try {
        _stopActiveCueAudio();
        var audio = new Audio(clipUrl);
        audio.volume = 0.85;
        VN._activeCueAudio = audio;
        var maxSec = Number((VN.voiceManifest && VN.voiceManifest.clip_max_sec != null) ? VN.voiceManifest.clip_max_sec : 2.0);
        if (maxSec > 0.3) {
          var fadeMs = 240;
          var holdMs = Math.max(250, Math.round(maxSec * 1000) - fadeMs);
          VN._cueStopTimer = setTimeout(function () {
            if (VN._activeCueAudio !== audio) return;
            var step = 0;
            var steps = 8;
            var startVol = audio.volume;
            VN._cueFadeTimer = setInterval(function () {
              step += 1;
              if (VN._activeCueAudio !== audio || step >= steps) {
                _stopActiveCueAudio();
                return;
              }
              try { audio.volume = Math.max(0.01, startVol * (1 - step / steps)); } catch (_) {}
            }, Math.round(fadeMs / steps));
          }, holdMs);
        }
        audio.onended = function () {
          if (VN._activeCueAudio === audio) _stopActiveCueAudio();
        };
        audio.play().catch(function () {});
        return;
      } catch (e) {}
    }

    // 2) Optional Edge Online Neural voice mode (only when browser genuinely provides neural voices — never Kangkang!)
    if (VN.voiceMode === "neural") {
      var voice = _pickHighQualityVoice(profile);
      if (voice) {
        try {
          var cueWord = _pickCueInterjection(profile, mood, text);
          if (cueWord && cueWord !== "……") {
            window.speechSynthesis.cancel();
            var utt = new SpeechSynthesisUtterance(cueWord);
            utt.voice = voice;
            utt.lang = voice.lang || "zh-CN";
            var basePitch = profile.gender === "male" ? 0.94 : (profile.archetype === "sweet_f" ? 1.12 : (profile.archetype === "cool_f" ? 0.98 : 1.04));
            utt.pitch = mood === "surprised" ? Math.min(1.4, basePitch + 0.08) : (mood === "sad" ? Math.max(0.75, basePitch - 0.06) : basePitch);
            utt.rate = mood === "angry" || mood === "surprised" ? 1.08 : 1.0;
            utt.volume = 0.85;
            window.speechSynthesis.speak(utt);
            return;
          }
        } catch (e) {}
      }
    }

    // 3) Scheme B default: clean, crisp Galgame dialogue micro-click (no awkward buzz synth!)
    _playPageFlipSfx("narr");
  }

  function _playDialoguePageAudio(page, forcePlay) {
    if (!page || VN.voiceMode === "off") return;
    if (
      !forcePlay &&
      page.kind === "dialogue" &&
      window.ExtCenterUI &&
      typeof window.ExtCenterUI.isVoiceEnabled === "function" &&
      window.ExtCenterUI.isVoiceEnabled()
    ) {
      return;
    }
    if (page.kind === "system") {
      _playPageFlipSfx("system");
      return;
    }
    if (page.kind !== "dialogue") {
      _playPageFlipSfx("narr");
      return;
    }
    if (page.isProtagonist) {
      _playPageFlipSfx("narr");
      return;
    }
    var hasBoundVoice = !!(
      VN.voiceManifest &&
      VN.voiceManifest.actor_bindings &&
      page.speakerLabel &&
      VN.voiceManifest.actor_bindings[page.speakerLabel]
    );
    if ((!page.speaker || page.speaker.isWorldCard) && !hasBoundVoice) {
      _playPageFlipSfx("narr");
      return;
    }
    var actorKey = (page.speaker && page.speaker.key) || page.speakerLabel || "";
    var cueKey = VN.turnKey + ":" + VN.pageIndex + ":" + actorKey;
    var now = Date.now();
    if (!forcePlay && cueKey === VN.lastCueKey && (now - VN.lastCueTs) < 500) return;
    VN.lastCueKey = cueKey;
    VN.lastCueTs = now;
    _playActorCueVoice(page.speaker, page.mood || "normal", page.text || "", page.speakerLabel || "", forcePlay);
  }

  // ---- 3. Restrained, Lore-Safe Sprite Touch Feedback (No OOC monologues, No manual mood override) ----
  function _pickSubtleTouchReaction(actor, zone, streak) {
    var profile = _resolveActorVoiceProfile(actor, actor && actor.name);
    var aff = typeof actor.affection === "number" ? actor.affection : 30;
    var blob = (actor.name || "") + " " + (actor.role || "") + " " + (actor.personality || "");
    var isHostile = aff < 0 || /敌对|凶狠|反派|武装/.test(blob);

    if (streak >= 3) {
      if (isHostile) return { mood: "angry", line: "……停手。" };
      if (profile.archetype === "cool_f" || profile.archetype === "calm_m") return { mood: "angry", line: "……够了。" };
      return { mood: "shy", line: "唔、别闹……" };
    }
    if (isHostile) {
      return { mood: "angry", line: "……？" };
    }
    if (zone === "headpat") {
      if (profile.archetype === "cool_f") return { mood: "shy", line: "……嗯？" };
      if (profile.archetype === "sweet_f") return { mood: aff >= 50 ? "happy" : "shy", line: aff >= 50 ? "嗯～" : "诶……？" };
      if (profile.archetype === "calm_m" || profile.archetype === "youth_m") return { mood: "surprised", line: "嗯……？" };
      return { mood: "shy", line: "嗯……？" };
    }
    if (profile.archetype === "cool_f") return { mood: "serious", line: "……有事？" };
    if (profile.archetype === "sweet_f") return { mood: "surprised", line: "嗯？" };
    if (profile.archetype === "calm_m") return { mood: "serious", line: "嗯？" };
    return { mood: "happy", line: "嗯？" };
  }

  function vnTouchActor(ev, actorKey) {
    if (ev) {
      ev.stopPropagation();
      ev.preventDefault();
    }
    // Hard guard: never trigger sprite touch when choices overlay, backlog, or UI-hidden is active
    if (VN.choicesOpen || VN.uiHidden || VN.backlogOpen) return;

    var actor = null;
    for (var i = 0; i < VN.currentRoster.length; i++) {
      if (VN.currentRoster[i].key === actorKey) { actor = VN.currentRoster[i]; break; }
    }
    if (!actor) return;

    var zone = "poke";
    if (ev && ev.currentTarget && ev.currentTarget.getBoundingClientRect) {
      var rect = ev.currentTarget.getBoundingClientRect();
      var relY = (ev.clientY - rect.top) / Math.max(rect.height, 1);
      if (relY < 0.36) zone = "headpat";
    }

    var prev = VN.touchState[actorKey];
    var now = Date.now();
    var streak = (prev && (now - prev.ts) < 4200) ? (prev.streak + 1) : 1;
    if (prev && prev.timer) clearTimeout(prev.timer);

    var react = _pickSubtleTouchReaction(actor, zone, streak);
    _playActorCueVoice(actor, react.mood, react.line, actor.name, true);

    var timer = setTimeout(function () {
      if (VN.touchState[actorKey] && VN.touchState[actorKey].ts === now) {
        delete VN.touchState[actorKey];
        if (VN.mode === "vn") U._renderVnView({ skipTyping: true });
      }
    }, 1850);

    VN.touchState[actorKey] = {
      line: react.line,
      mood: react.mood,
      zone: zone,
      ts: now,
      streak: streak,
      timer: timer,
    };
    U._renderVnView({ skipTyping: true });
  }

  function vnCycleVoiceMode() {
    var order = ["sfx", "neural", "off"];
    var cur = order.indexOf(VN.voiceMode) !== -1 ? VN.voiceMode : "sfx";
    var idx = order.indexOf(cur);
    VN.voiceMode = order[(idx + 1) % order.length];
    try {
      localStorage.setItem("agy_tavern_vn_voice_mode", VN.voiceMode);
    } catch (e) {}
    var hasPack = !!(VN.voiceManifest && (VN.voiceManifest.has_any_voice || VN.voiceManifest.online_ready || VN.voiceManifest.installed));
    var labels = {
      sfx: hasPack ? "🎧 已切换为「剧场角色语音 + 清脆翻页音效」" : "🔔 已切换为「方案 B：清脆翻页音效」（可在语音包管理中开启语音库）",
      neural: "🗣️ 已切换为「语音包 / Edge 在线神经短语气音」",
      off: "🔇 已关闭 Galgame 舞台音效",
    };
    U._notify(labels[VN.voiceMode] || "");
    if (VN.voiceMode !== "off") _playPageFlipSfx("choice");
    U._renderVnView({ skipTyping: true });
  }

  _loadVoicePackManifestOnce();
  U._requestSpriteCutout = _requestSpriteCutout;
  U._playDialoguePageAudio = _playDialoguePageAudio;
  U._playPageFlipSfx = _playPageFlipSfx;
  U._describeSpeakerVoice = _describeSpeakerVoice;
  window.vnSyncVoicePackManifest = vnSyncVoicePackManifest;
  window.vnResolveSpeakerVoiceInfo = _describeSpeakerVoice;
  window.vnRerollSpeakerVoice = vnRerollSpeakerVoice;
  window.vnReplayCurrentVoice = vnReplayCurrentVoice;
  window.vnTouchActor = vnTouchActor;
  window.vnCycleVoiceMode = vnCycleVoiceMode;
})();

document.addEventListener("DOMContentLoaded", function () { if (document.body && typeof isVnStageMode === "function") document.body.classList.toggle("vn-active", isVnStageMode()); });
