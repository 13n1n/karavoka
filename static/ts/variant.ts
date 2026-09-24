export async function switchVariant(video: HTMLVideoElement, url: string): Promise<void> {
  const time = video.currentTime;
  const wasPlaying = !video.paused && !video.ended;
  await new Promise<void>((resolve) => {
    const onLoaded = () => {
      video.removeEventListener("loadedmetadata", onLoaded);
      resolve();
    };
    video.addEventListener("loadedmetadata", onLoaded);
    video.src = url;
    video.load();
  });
  await new Promise<void>((resolve) => {
    if (Math.abs(video.currentTime - time) < 0.05) {
      resolve();
      return;
    }
    const onSeeked = () => {
      video.removeEventListener("seeked", onSeeked);
      resolve();
    };
    video.addEventListener("seeked", onSeeked);
    video.currentTime = time;
  });
  if (wasPlaying) {
    await video.play();
  }
}
