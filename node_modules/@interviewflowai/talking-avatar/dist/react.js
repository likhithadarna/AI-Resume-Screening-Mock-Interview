import { jsx as T } from "react/jsx-runtime";
import { forwardRef as k, useRef as r, useState as v, useImperativeHandle as V, useEffect as u } from "react";
import { A as x, T as E } from "./TalkingAvatar-C1bLAM_K.js";
const q = k(function({ avatarUrl: t = x.female, morphTargets: a, stream: o, status: A = "listening", modelUrl: h, streamDelayMs: l, onError: d, className: R, style: g }, w) {
  const m = r(null), [e, S] = v(null), n = r(d);
  n.current = d;
  const i = r(t);
  i.current = t;
  const s = r(a);
  s.current = a;
  const f = r(t);
  return V(w, () => e, [e]), u(() => {
    const c = new E({
      container: m.current,
      avatarUrl: i.current,
      morphTargets: s.current,
      modelUrl: h,
      streamDelayMs: l,
      onError: (p) => n.current ? n.current(p) : console.error(p)
    });
    return f.current = i.current, S(c), () => c.dispose();
  }, [h, l]), u(() => {
    !e || t === f.current || (f.current = t, e.setAvatar(t, s.current).catch(() => {
    }));
  }, [e, t]), u(() => {
    e?.setStatus(A);
  }, [e, A]), u(() => {
    e && (o ? e.attachStream(o).catch((c) => n.current?.(c)) : e.detachStream());
  }, [e, o]), /* @__PURE__ */ T("div", { ref: m, className: R, style: { width: "100%", height: "100%", ...g } });
});
export {
  q as TalkingAvatarView
};
//# sourceMappingURL=react.js.map
