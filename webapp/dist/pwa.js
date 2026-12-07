/*
 * Swasthya Sakhi — install the web app on a phone (PWA).
 *  - registers /sw.js (makes the app installable + quick to reopen)
 *  - adds an "Install" pill to the header, next to the language buttons
 *      Android / desktop Chrome / Edge: opens the browser's own install prompt
 *      iPhone / iPad (Safari, Chrome on iOS): shows "Add to Home Screen" steps
 *      anything else: shows the browser-menu steps
 *  - hides itself when already running as an installed app
 */
(function () {
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("/sw.js").catch(function () {});
    });
  }

  var deferred = null;
  var installed = window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true;
  var isIOS = /iphone|ipad|ipod/i.test(navigator.userAgent) ||
              (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);

  window.addEventListener("beforeinstallprompt", function (e) { e.preventDefault(); deferred = e; });
  window.addEventListener("appinstalled", function () {
    installed = true; deferred = null;
    var b = document.getElementById("sakhi-install"); if (b) b.remove();
  });

  function lang() {
    var btns = document.querySelectorAll("button");
    for (var i = 0; i < btns.length; i++) {
      var t = (btns[i].textContent || "").trim();
      if (t !== "मारवाड़ी" && t !== "हिन्दी" && t !== "English") continue;
      var bg = getComputedStyle(btns[i]).backgroundColor;
      if (bg && bg !== "rgba(0, 0, 0, 0)" && bg !== "transparent") return t === "English" ? "en" : t === "मारवाड़ी" ? "mwr" : "hi";
    }
    return "hi";
  }
  var T = {
    btn: { mwr: "इंस्टॉल करो", hi: "इंस्टॉल करें", en: "Install" },
    title: { mwr: "फोन पर स्वास्थ्य सखी इंस्टॉल करो", hi: "फ़ोन पर स्वास्थ्य सखी इंस्टॉल करें", en: "Install Swasthya Sakhi on your phone" },
    ios: {
      mwr: ["नीचै (या ऊपर) <b>Share</b> बटन <span style='font-size:16px'>⎋</span> दबाओ", "<b>Add to Home Screen</b> चुणो", "ऊपर <b>Add</b> दबाओ — होम स्क्रीन पर ऐप आ जासी"],
      hi: ["नीचे (या ऊपर) <b>Share</b> बटन <span style='font-size:16px'>⎋</span> दबाएं", "<b>Add to Home Screen</b> चुनें", "ऊपर <b>Add</b> दबाएं — होम स्क्रीन पर ऐप आ जाएगा"],
      en: ["Tap the <b>Share</b> button <span style='font-size:16px'>⎋</span> (bottom or top bar)", "Choose <b>Add to Home Screen</b>", "Tap <b>Add</b> — the app appears on your home screen"]
    },
    other: {
      mwr: ["Chrome में ऊपर <b>⋮</b> मेनू खोलो", "<b>Install app</b> या <b>Add to Home screen</b> चुणो", "<b>Install</b> दबाओ"],
      hi: ["Chrome में ऊपर <b>⋮</b> मेनू खोलें", "<b>Install app</b> या <b>Add to Home screen</b> चुनें", "<b>Install</b> दबाएं"],
      en: ["Open the <b>⋮</b> menu in Chrome", "Choose <b>Install app</b> or <b>Add to Home screen</b>", "Tap <b>Install</b>"]
    },
    ok: { mwr: "ठीक है", hi: "ठीक है", en: "OK" }
  };

  function showSteps() {
    var l = lang(), steps = (isIOS ? T.ios : T.other)[l];
    var o = document.createElement("div");
    o.style.cssText = "position:fixed;inset:0;z-index:99;background:rgba(9,13,22,.6);display:flex;align-items:flex-end;justify-content:center;padding:16px";
    o.innerHTML = '<div style="width:100%;max-width:400px;background:#fff;border-radius:20px;padding:20px 18px 16px;box-shadow:0 18px 40px rgba(0,0,0,.25);font-family:inherit">' +
      '<div style="display:flex;align-items:center;gap:10px;margin-bottom:12px"><img src="/icons/icon-192.png" alt="" style="width:40px;height:40px;border-radius:10px">' +
      '<div style="font-size:15px;font-weight:800;color:#0F5C55">' + T.title[l] + "</div></div>" +
      steps.map(function (s, i) {
        return '<div style="display:flex;gap:10px;align-items:flex-start;margin:8px 0"><span style="flex:none;width:22px;height:22px;border-radius:50%;background:#36B878;color:#fff;font-size:12px;font-weight:800;display:flex;align-items:center;justify-content:center">' + (i + 1) + '</span><span style="font-size:14px;color:#1f2d2a;line-height:1.4">' + s + "</span></div>";
      }).join("") +
      '<button type="button" style="margin-top:12px;width:100%;border:0;border-radius:14px;padding:12px;background:#36B878;color:#fff;font-weight:700;font-size:15px;font-family:inherit">' + T.ok[l] + "</button></div>";
    o.addEventListener("click", function (e) { if (e.target === o || e.target.tagName === "BUTTON") o.remove(); });
    document.body.appendChild(o);
  }

  function onClick() {
    if (deferred) {
      deferred.prompt();
      deferred.userChoice.finally(function () { deferred = null; });
    } else {
      showSteps();
    }
  }

  // Narrow phones (<= 380 px): icon-only pill so the 3 language buttons still fit.
  var st = document.createElement("style");
  st.textContent = "@media (max-width:380px){#sakhi-install span{display:none}#sakhi-install{padding:5px 7px!important;margin-right:4px!important}}";
  (document.head || document.documentElement).appendChild(st);

  function inject() {
    if (installed || document.getElementById("sakhi-install")) return;
    var langBtn = null, btns = document.querySelectorAll("button");
    for (var i = 0; i < btns.length; i++) {
      var t = (btns[i].textContent || "").trim();
      if (t === "मारवाड़ी" || t === "हिन्दी" || t === "English") { langBtn = btns[i]; break; }
    }
    if (!langBtn || !langBtn.parentElement) return;
    var b = document.createElement("button");
    b.id = "sakhi-install";
    b.type = "button";
    b.setAttribute("aria-label", "Install app");
    b.style.cssText = "display:inline-flex;align-items:center;gap:4px;margin-right:6px;border:1px solid #36B878;background:#fff;color:#0F5C55;border-radius:999px;padding:4px 10px;font-size:11px;font-weight:700;line-height:1.2;cursor:pointer;white-space:nowrap;font-family:inherit";
    b.innerHTML = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M12 3v12m0 0l-5-5m5 5l5-5M5 21h14" stroke="#36B878" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></svg><span></span>';
    b.querySelector("span").textContent = T.btn[lang()];
    b.addEventListener("click", onClick);
    langBtn.parentElement.insertBefore(b, langBtn);
  }

  function relabel() {
    var b = document.getElementById("sakhi-install");
    if (b) { var s = b.querySelector("span"), want = T.btn[lang()]; if (s.textContent !== want) s.textContent = want; }
  }

  // The kiosk re-renders its header per screen: keep the pill present + in the right language.
  new MutationObserver(function () { inject(); relabel(); }).observe(document.documentElement, { childList: true, subtree: true });
  document.addEventListener("click", function () { setTimeout(relabel, 50); }, true);
})();
