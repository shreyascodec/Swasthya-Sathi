/*
 * Swasthya Sakhi — demo ABHA / Aadhaar identity for the kiosk bundle.
 *
 * The built kiosk calls window.__sakhiId at five patched points:
 *   submit(type, number, next)   ID screen: verify against /api/id/lookup, else show an error
 *   renderEntryExtras(el, type)  ID screen: tap-to-fill chips with the 4 demo IDs
 *   maskedMobile()               OTP screen: "******0903" from the ABHA profile
 *   renderProfileCard(el)        OTP success: the verified ABHA profile card
 *   renderReportCard(el)         Doctor report: patient identity block
 *   clear()                      "skip ID" — forget any earlier visitor
 * The verified ID is attached to the server session as soon as the kiosk
 * creates it (POST /api/session -> POST /api/session/{sid}/patient), and is
 * forgotten when the visit ends (POST /api/avatar/end) or the page reloads.
 */
(function () {
  var state = { current: null, demo: null };

  function hindi() {
    var btns = Array.prototype.slice.call(document.querySelectorAll("button"));
    for (var i = 0; i < btns.length; i++) {
      var t = (btns[i].textContent || "").trim();
      if (t !== "हिन्दी" && t !== "English") continue;
      var bg = getComputedStyle(btns[i]).backgroundColor;
      if (bg && bg !== "rgba(0, 0, 0, 0)" && bg !== "transparent") return t === "हिन्दी";
    }
    return true;
  }
  function L(hi, en) { return hindi() ? hi : en; }
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); }
  function age(p) { var y = parseInt(p.yearOfBirth, 10); return y ? (new Date().getFullYear() - y) : null; }

  function loadDemo() {
    if (state.demo) return Promise.resolve(state.demo);
    return fetch("/api/id/demo").then(function (r) { return r.json(); }).then(function (d) { state.demo = d; return d; });
  }

  // --- attach the verified ID to the session once the kiosk creates it ------
  var realFetch = window.fetch.bind(window);
  window.fetch = function (input, init) {
    var url = typeof input === "string" ? input : (input && input.url) || "";
    var method = ((init && init.method) || (input && input.method) || "GET").toUpperCase();
    var p = realFetch(input, init);
    if (method === "POST" && /\/api\/avatar\/end$/.test(url)) state.current = null;
    if (method === "POST" && /\/api\/session$/.test(url) && state.current) {
      var cur = state.current;
      p.then(function (r) { return r.clone().json(); }).then(function (snap) {
        if (!snap || !snap.session_id) return;
        return realFetch("/api/session/" + snap.session_id + "/patient", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id_type: cur.id_type, number: cur.number })
        });
      }).catch(function () {});
    }
    return p;
  };

  function toast(el, msg) {
    var box = el && el.querySelector("[data-sakhi-err]");
    if (box) { box.textContent = msg; box.style.display = msg ? "block" : "none"; }
  }

  window.__sakhiId = {
    clear: function () { state.current = null; },

    submit: function (type, number, next) {
      var host = document.querySelector("[data-sakhi-extras]");
      toast(host, "");
      fetch("/api/id/lookup", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id_type: type, number: number })
      }).then(function (r) {
        if (!r.ok) throw new Error("notfound");
        return r.json();
      }).then(function (d) {
        state.current = { id_type: type, number: number, data: d };
        next();
      }).catch(function () {
        state.current = null;
        toast(host, type === "abha"
          ? L("यह ABHA ID नहीं मिली। कृपया नीचे दी गई डेमो ID में से चुनें।", "ABHA ID not found. Please pick one of the demo IDs below.")
          : L("यह आधार नंबर नहीं मिला। कृपया नीचे दी गई डेमो ID में से चुनें।", "Aadhaar number not found. Please pick one of the demo IDs below."));
      });
    },

    renderEntryExtras: function (el, type) {
      if (el.getAttribute("data-sakhi-type") === type) return;
      el.setAttribute("data-sakhi-type", type);
      el.setAttribute("data-sakhi-extras", "1");
      el.innerHTML = '<p data-sakhi-err style="display:none;margin:6px 0 0;font-size:12px;font-weight:600;color:#c0392b"></p>' +
        '<p style="margin:12px 0 6px;font-size:10px;font-weight:700;letter-spacing:.06em;color:#966a10">' +
        esc(L("डेमो IDs — भरने के लिए टैप करें", "DEMO IDs — TAP TO FILL")) + '</p><div data-chips style="display:flex;flex-wrap:wrap;gap:6px"></div>';
      loadDemo().then(function (list) {
        var wrap = el.querySelector("[data-chips]");
        list.filter(function (x) { return x.id_type === type; }).forEach(function (x) {
          var b = document.createElement("button");
          b.type = "button";
          b.style.cssText = "border:1px solid #cfe8dc;background:#f2fbf6;border-radius:12px;padding:6px 10px;text-align:left;cursor:pointer;font-family:inherit";
          b.innerHTML = '<span style="display:block;font-size:12px;font-weight:700;color:#0F5C55;letter-spacing:.02em">' + esc(x.display) +
            '</span><span style="display:block;font-size:10px;color:#4a5b57">' + esc(x.name) + "</span>";
          b.onclick = function () {
            var input = el.parentElement && el.parentElement.querySelector("input");
            if (!input) return;
            var setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
            setter.call(input, x.number);
            input.dispatchEvent(new Event("input", { bubbles: true }));
            toast(el, "");
          };
          wrap.appendChild(b);
        });
      }).catch(function () {});
    },

    maskedMobile: function () {
      var c = state.current;
      return c && c.data && c.data.profile ? c.data.profile.mobile : null;
    },

    _card: function (compact) {
      var c = state.current;
      if (!c || !c.data) return "";
      var p = c.data.profile, ld = p.localizedDetails || {}, a = age(p);
      var hi = hindi();
      var name = hi && ld.name ? ld.name : p.name;
      var place = (hi ? (ld.districtName || p.districtName) + ", " + (ld.stateName || p.stateName)
                      : p.districtName + ", " + p.stateName);
      var rows = [
        [L("आभा संख्या", "ABHA number"), p.ABHANumber],
        [L("आभा पता", "ABHA address"), p.preferredAbhaAddress],
        [L("उम्र / लिंग", "Age / Gender"), (a ? a + (hi ? " वर्ष" : " y") : "—") + " · " + (hi ? (ld.gender || "महिला") : "Female")],
        [L("मोबाइल", "Mobile"), p.mobile],
        [L("पता", "Location"), place]
      ];
      if (c.id_type === "aadhaar") rows.push([L("आधार", "Aadhaar"), c.data.aadhaar_masked]);
      var html = '<div style="margin-top:' + (compact ? "0" : "14px") + ';width:100%;max-width:320px;text-align:left;border-radius:16px;background:#fff;border:1px solid #d7ece2;box-shadow:0 4px 14px rgba(15,92,85,.08);padding:12px 14px">' +
        '<div style="display:flex;align-items:center;gap:10px;margin-bottom:8px">' +
        '<div style="width:38px;height:38px;border-radius:50%;background:#0F5C55;color:#fff;display:flex;align-items:center;justify-content:center;font-weight:800">' + esc((p.firstName || "?")[0]) + "</div>" +
        '<div style="flex:1"><div style="font-size:14px;font-weight:800;color:#0F5C55">' + esc(name) + "</div>" +
        '<div style="font-size:10px;font-weight:700;color:#36B878">✓ ' + esc(L("ABHA सत्यापित", "ABHA verified")) + " · " + esc(p.status) + "</div></div>" +
        '<span style="font-size:9px;font-weight:800;color:#966a10;background:#fdf3dc;border-radius:8px;padding:2px 6px">DEMO</span></div>';
      rows.forEach(function (r) {
        html += '<div style="display:flex;justify-content:space-between;gap:10px;padding:3px 0;border-top:1px dashed #eef4f1">' +
          '<span style="font-size:11px;color:#4a5b57">' + esc(r[0]) + '</span><span style="font-size:11px;font-weight:700;color:#1f2d2a;text-align:right">' + esc(r[1]) + "</span></div>";
      });
      return html + "</div>";
    },

    renderProfileCard: function (el) {
      var html = this._card(false);
      if (el.innerHTML !== html) el.innerHTML = html;
    },

    renderReportCard: function (el) {
      if (!state.current) { el.innerHTML = ""; return; }
      var html = '<div style="border-radius:16px;background:#fff;padding:12px 16px;box-shadow:0 1px 2px rgba(0,0,0,.05)">' +
        '<p style="margin:0 0 6px;font-size:11px;font-weight:700;letter-spacing:.04em;text-transform:uppercase;color:#4a5b57">' +
        esc(L("मरीज़ (ABHA)", "Patient (ABHA)")) + "</p>" + this._card(true).replace("max-width:320px", "max-width:none").replace(/box-shadow:[^;]+;/, "").replace("border:1px solid #d7ece2;", "border:0;").replace("padding:12px 14px", "padding:0") + "</div>";
      if (el.innerHTML !== html) el.innerHTML = html;
    }
  };
})();
