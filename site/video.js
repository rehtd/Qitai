'use strict';

(() => {
  const video = document.getElementById('promo');
  const cover = document.getElementById('play');
  const quality = document.getElementById('quality');
  const save = document.getElementById('save');
  const chapters = document.getElementById('chapters');
  const timeline = document.getElementById('timeline');
  const error = document.getElementById('play-error');
  let seekTo = 0;

  // Keep native controls for playback, fullscreen, keyboard and no-script users.
  function play() {
    error.hidden = true;
    video.controls = true;
    cover.hidden = true;
    video.play().catch(reason => {
      if (reason.name !== 'AbortError' && reason.name !== 'NotAllowedError') error.hidden = false;
    });
  }

  function seek(seconds) {
    if (video.readyState >= HTMLMediaElement.HAVE_METADATA) {
      video.currentTime = seconds;
      seekTo = 0;
    } else {
      seekTo = seconds;
    }
  }

  function setSource() {
    const file = quality.selectedOptions[0].dataset.file;
    save.href = file;
    if (video.src === save.href) return;
    const resume = !video.paused && !video.ended;
    const time = video.ended ? 0 : seekTo || video.currentTime;
    error.hidden = true;
    seekTo = time;
    // A paused frame still needs metadata to restore its position.
    video.preload = time ? 'metadata' : 'none';
    video.src = file;
    if (resume) play();
  }

  video.addEventListener('loadedmetadata', () => {
    if (seekTo) seek(seekTo);
  });
  video.addEventListener('play', () => {
    cover.hidden = true;
    video.controls = true;
    error.hidden = true;
  });
  video.addEventListener('error', () => {
    error.hidden = false;
    cover.hidden = true;
    video.controls = true;
  });
  cover.onclick = () => {
    play();
    video.focus({preventScroll:true});
  };
  chapters.onclick = () => {
    timeline.hidden = !timeline.hidden;
    chapters.setAttribute('aria-expanded', String(!timeline.hidden));
  };
  for (const button of timeline.querySelectorAll('button')) {
    button.onclick = () => {
      seek(Number(button.dataset.at));
      play();
      video.focus({preventScroll:true});
      video.scrollIntoView({block:'nearest'});
    };
  }
  quality.value = matchMedia('(max-width: 850px), (pointer: coarse)').matches ||
    navigator.connection?.saveData ? '720p' : '1080p';
  quality.onchange = setSource;
  setSource();
  video.controls = false;
  cover.hidden = chapters.hidden = quality.hidden = false;
})();
