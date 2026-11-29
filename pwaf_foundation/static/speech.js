/* Optional speech output for the viewer, using browser voices or app-provided audio. */
(() => {
  const {locale, tr} = PWAF;
  const synth = window.speechSynthesis;
  const available = Boolean(synth && window.SpeechSynthesisUtterance);
  let active;

  function voiceLocale(tag) {
    try {
      return new Intl.Locale(tag.replaceAll('_', '-'));
    } catch {
      return null;
    }
  }

  function sameLanguage(left, right) {
    return left && right && left.language === right.language &&
      left.maximize().script === right.maximize().script;
  }

  function voices() {
    return available ? synth.getVoices() : [];
  }

  function stop() {
    active?.();
  }

  function play(target, start, release) {
    stop();
    return new Promise((resolve, reject) => {
      function finish(result, error) {
        if (active !== cancel) return;
        active = undefined;
        target.removeEventListener('end', ended);
        target.removeEventListener('ended', ended);
        target.removeEventListener('error', failed);
        release(result);
        if (error) reject(error);
        else resolve(result);
      }
      const cancel = () => finish(false);
      const ended = () => finish(true);
      const failed = () => finish(false, new Error(tr('Speech playback failed.')));
      active = cancel;
      target.addEventListener('end', ended);
      target.addEventListener('ended', ended);
      target.addEventListener('error', failed);
      try {
        Promise.resolve(start()).catch(failed);
      } catch {
        failed();
      }
    });
  }

  async function speak(text, {language, voiceURI, volume = 1} = {}) {
    if (!available) throw new Error(tr('Browser speech is unavailable.'));
    if (typeof text !== 'string' || !text.trim()) {
      throw new TypeError(tr('Speech text is required.'));
    }
    const wording = voiceLocale(language ?? locale.language);
    if (!wording) throw new RangeError(tr('Invalid speech language.'));
    const region = locale.region && voiceLocale(locale.region);
    const preferred = language === undefined && sameLanguage(wording, region) ? region : wording;
    const installed = voices();
    const matching = installed.filter(voice => sameLanguage(preferred, voiceLocale(voice.lang)));
    const voice = voiceURI === undefined
      ? matching.find(voice => voiceLocale(voice.lang).baseName === preferred.baseName) ??
        matching.find(voice => voice.default) ?? matching[0]
      : installed.find(voice => voice.voiceURI === voiceURI);
    if (voiceURI !== undefined && !voice) throw new Error(tr('The requested voice is unavailable.'));
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = preferred.baseName;
    if (voice) utterance.voice = voice;
    utterance.volume = volume;
    return play(utterance, () => synth.speak(utterance), completed => {
      if (!completed) synth.cancel();
    });
  }

  async function playAudio(url, {volume = 1} = {}) {
    const audio = new Audio();
    audio.volume = volume;
    return play(audio, () => {
      audio.src = url;
      return audio.play();
    }, () => {
      audio.pause();
      audio.removeAttribute('src');
      audio.load();
    });
  }

  window.addEventListener('pagehide', stop);
  PWAF.speech = {available, voices, speak, playAudio, stop};
})();
