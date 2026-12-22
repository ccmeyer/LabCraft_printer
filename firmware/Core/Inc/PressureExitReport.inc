// Shared with the host formatting test. REPORT supplies line numbering,
// the UART budget and cancellation on a new HELLO.
REPORT("exit id=%lu generation=%lu boot=%lu count=%u", session, generation, exits.boot, unsigned(exits.count));
if (exits.count) {
  const auto& x = exits;
  REPORT("request id=%lu generation=%lu session=%lu seq=%lu ms=%lu fence=%lu prior=%ld saved=%ld continuity=%lu rejects=%lu",
         session, generation, x.session, x.sequence, x.requestMs, x.fence, x.prior, x.saved, x.continuity, x.rejects);
  for (unsigned i = 0; i < 4; ++i) {
    const auto& s = x.slots[i];
    REPORT("read id=%lu generation=%lu slot=%u serial=%lu ms=%lu,%lu raw=%u vacuum=%u reason=%u",
           session, generation, i, s.serial, s.start, s.end, unsigned(s.raw), unsigned(s.vacuum), unsigned(s.reason));
  }
  REPORT("reset id=%lu generation=%lu switch=%lu handoff=%lu open=%lu high=%u arm=%lu from=%ld rate=%lu timeout=%lu",
         session, generation, x.switched, x.handoffId, x.opened, unsigned(x.high), x.armed, x.from, x.rate, x.timeout);
  REPORT("settle id=%lu generation=%lu observed=%lu target=%ld end=%ld edges=%lu,%lu reason=%u close=%lu fence=%lu low=%u waits=%u ticks=%lu ok=%u",
         session, generation, x.observed, x.target, x.end, x.requested, x.emitted, unsigned(x.reason), x.closed,
         x.closeFence, unsigned(x.low), unsigned(x.slices), x.ticks, unsigned(x.reset));
  REPORT("outcome id=%lu generation=%lu stage=%u stop=%u fault=%lu interrupted_travel=%u finished=%u decision=%lu latest=%lu restored=%ld retired=%u",
         session, generation, unsigned(x.stage), unsigned(x.stop), x.fault, unsigned(x.travel), unsigned(x.finished),
         x.decision, x.latest, x.restored, unsigned(x.retired));
}
