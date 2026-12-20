const CONTEXT_MENU_ID = "evfleetos-send-selection";

function configurePopupBehavior() {
  if (chrome.sidePanel && chrome.sidePanel.setPanelBehavior) {
    // Open the compact toolbar popup on icon click rather than docking a tall side panel
    chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: false }).catch(() => {});
  }
}

function registerContextMenu() {
  if (!chrome.contextMenus) return;
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({
      id: CONTEXT_MENU_ID,
      title: "Send to EV FleetOS",
      contexts: ["selection"],
    });
  });
}

configurePopupBehavior();

chrome.runtime.onInstalled.addListener(() => {
  configurePopupBehavior();
  registerContextMenu();
});

chrome.runtime.onStartup.addListener(() => {
  configurePopupBehavior();
  registerContextMenu();
});

if (chrome.contextMenus) {
  chrome.contextMenus.onClicked.addListener((info, tab) => {
    if (info.menuItemId !== CONTEXT_MENU_ID || !info.selectionText) return;

    const payload = {
      text: info.selectionText.trim(),
      sourceUrl: tab?.url || "",
      capturedAt: Date.now(),
    };

    chrome.storage.local.set({ pendingCapture: payload }, () => {
      if (chrome.action?.setBadgeBackgroundColor) {
        chrome.action.setBadgeBackgroundColor({ color: "#00D4AA" }).catch(() => {});
      }
      if (chrome.action?.setBadgeText) {
        chrome.action.setBadgeText({ text: "1" }).catch(() => {});
      }
      if (chrome.action?.openPopup) {
        chrome.action.openPopup().catch(() => {});
      }
      chrome.runtime.sendMessage({ type: "EVFLEETOS_CAPTURE", payload }).catch(() => {});
    });
  });
}
