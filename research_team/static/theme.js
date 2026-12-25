// Loaded in the head, before the page is drawn, so that a chosen theme does not flash.
// Without a choice the page follows the device.
const chosenTheme = localStorage.getItem("theme");
if (chosenTheme) document.documentElement.dataset.theme = chosenTheme;
