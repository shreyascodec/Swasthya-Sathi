/*
 * Drop-in <brenin-avatar> element backed by a direct Tavus CVI (Daily) room.
 *
 * The kiosk bundle creates <brenin-avatar session-token=...> and then:
 *   - waits for a live <video> inside it (or a "ready"/"connected" event),
 *   - listens for "avatar-speaking" events ({detail:{speaking:bool}}),
 *   - speaks lines via POST /api/avatar/say (because this element has no say()),
 *   - calls el.interrupt(), el.mute(), el.client.dailyCall, el.terminate().
 * session-token is the Tavus conversation_url returned by /api/avatar/session.
 * The kiosk never sends audio/video: we join with mic and camera OFF.
 */
(function () {
  if (window.customElements && window.customElements.get("brenin-avatar")) return;

  var DAILY_SRC = "https://unpkg.com/@daily-co/daily-js";
  var dailyLoading = null;
  function loadDaily() {
    if (window.Daily || window.DailyIframe) return Promise.resolve(window.Daily || window.DailyIframe);
    if (dailyLoading) return dailyLoading;
    dailyLoading = new Promise(function (resolve, reject) {
      var s = document.createElement("script");
      s.src = DAILY_SRC;
      s.async = true;
      s.onload = function () { resolve(window.Daily || window.DailyIframe); };
      s.onerror = function () { dailyLoading = null; reject(new Error("daily-js failed to load")); };
      document.head.appendChild(s);
    });
    return dailyLoading;
  }

  class TavusAvatar extends HTMLElement {
    constructor() {
      super();
      this.client = { dailyCall: null, localStream: null };
      this._video = null;
      this._stream = null;
      this._started = false;
      this._convId = null;
    }

    connectedCallback() {
      if (!this._video) {
        var wrap = document.createElement("div");
        wrap.className = "brenin-avatar-wrapper";
        wrap.style.cssText = "width:100%;height:100%;position:relative;overflow:hidden;border-radius:inherit";
        var v = document.createElement("video");
        v.className = "brenin-avatar-video-el";
        v.autoplay = true;
        v.playsInline = true;
        v.muted = false;
        v.style.cssText = "width:100%;height:100%;object-fit:cover;border-radius:inherit;background:transparent";
        wrap.appendChild(v);
        this.appendChild(wrap);
        this._video = v;
      }
      if (this.getAttribute("auto-start") !== "false") this.start();
    }

    _emit(name, detail) {
      this.dispatchEvent(new CustomEvent(name, { detail: detail, bubbles: false }));
    }

    async start() {
      if (this._started) return;
      var url = this.getAttribute("session-token");
      if (!url) return;
      this._started = true;
      this._convId = (url.split("/").filter(Boolean).pop() || "").split("?")[0];
      try {
        var Daily = await loadDaily();
        var call = Daily.createCallObject({ audioSource: false, videoSource: false, subscribeToTracksAutomatically: true });
        this.client.dailyCall = call;
        var self = this;
        call.on("track-started", function (ev) { self._onTrack(ev); });
        call.on("track-stopped", function (ev) { self._onTrackStopped(ev); });
        call.on("app-message", function (ev) { self._onAppMessage(ev && ev.data); });
        call.on("joined-meeting", function () { self._emit("joined", true); self._emit("connected", true); });
        call.on("error", function (ev) { console.warn("[tavus] daily error", ev); });
        await call.join({ url: url, startVideoOff: true, startAudioOff: true });
      } catch (e) {
        console.warn("[tavus] join failed", e);
        this._started = false;
      }
    }

    _onTrack(ev) {
      if (!ev || !ev.participant || ev.participant.local || !ev.track) return;
      if (!this._stream) this._stream = new MediaStream();
      var kind = ev.track.kind;
      this._stream.getTracks().forEach(function (t) { if (t.kind === kind) this._stream.removeTrack(t); }, this);
      this._stream.addTrack(ev.track);
      var v = this._video;
      if (v.srcObject !== this._stream) v.srcObject = this._stream;
      v.muted = false;
      v.volume = 1;
      var self = this;
      var p = v.play();
      if (p && p.catch) p.catch(function () { /* autoplay blocked until a tap */ });
      if (kind === "video") {
        v.addEventListener("playing", function () { self._emit("ready", true); self._emit("stream-ready", true); }, { once: true });
      }
    }

    _onTrackStopped(ev) {
      if (!ev || !ev.participant || ev.participant.local || !ev.track || !this._stream) return;
      try { this._stream.removeTrack(ev.track); } catch (e) { /* ignore */ }
    }

    _onAppMessage(m) {
      if (!m || m.message_type !== "conversation") return;
      var role = (m.properties && m.properties.role) || "";
      if (role === "user" || role === "replica") return; // "replica" duplicates "pal"
      if (m.event_type === "conversation.started_speaking") this._emit("avatar-speaking", { speaking: true });
      else if (m.event_type === "conversation.stopped_speaking") this._emit("avatar-speaking", { speaking: false });
    }

    interrupt() {
      var call = this.client.dailyCall;
      if (!call || !this._convId) return;
      try {
        call.sendAppMessage({ message_type: "conversation", event_type: "conversation.interrupt", conversation_id: this._convId }, "*");
      } catch (e) { /* ignore */ }
    }

    mute() {
      try { this.client.dailyCall && this.client.dailyCall.setLocalAudio(false); } catch (e) { /* ignore */ }
    }

    async terminate() {
      var call = this.client.dailyCall;
      this.client.dailyCall = null;
      if (!call) return;
      try { await call.leave(); } catch (e) { /* ignore */ }
      try { call.destroy(); } catch (e) { /* ignore */ }
    }

    disconnectedCallback() {
      // The kiosk re-parents this element between screens; only tear down when
      // it has really been removed (terminate() is called on visit end).
    }
  }

  window.customElements.define("brenin-avatar", TavusAvatar);
})();
