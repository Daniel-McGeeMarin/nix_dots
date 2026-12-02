import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland
import Quickshell.Wayland

// Caelestia-styled Bitwarden overlay for Hyprland/Wayland.
// Sized to match Caelestia's Material You Expressive launcher proportions
// (generous Rubik typography, 68px list items, 58px pill search bar, 760px
// drawer width) with full window-level keyboard shortcuts across every view.
ShellRoot {
    id: root

    // ── Live Caelestia Material You palette ───────────────────────────────────
    property var c: ({
        surface: "#0a0f0f",
        surfaceContainerLowest: "#000000",
        surfaceContainerLow: "#0e1514",
        surfaceContainer: "#131b1a",
        surfaceContainerHigh: "#192120",
        surfaceContainerHighest: "#1d2827",
        onSurface: "#dce8e6",
        onSurfaceVariant: "#a2adac",
        outline: "#6d7876",
        outlineVariant: "#3f4a49",
        primary: "#9bd0cc",
        onPrimary: "#0d4845",
        primaryContainer: "#255b58",
        onPrimaryContainer: "#b8ede9",
        secondaryContainer: "#27403e",
        onSecondaryContainer: "#a9c5c2",
        error: "#fa746f",
        errorContainer: "#871f21",
        onErrorContainer: "#ff9993",
        success: "#b5ccba",
        successContainer: "#374b3e",
        onSuccessContainer: "#d1e9d6"
    })

    readonly property string uiFont: "Rubik"
    readonly property string monoFont: "JetBrainsMono Nerd Font"
    readonly property string backendBin: Quickshell.env("BITWARDEN_BACKEND") || "vault-backend"
    readonly property string schemePath: (Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + "/.local/state")) + "/caelestia/scheme.json"

    function parseScheme(raw) {
        try {
            const data = JSON.parse(raw);
            const src = data.colours || {};
            const next = Object.assign({}, root.c);
            const keys = Object.keys(next);
            for (let i = 0; i < keys.length; i++) {
                const k = keys[i];
                if (typeof src[k] === "string" && (src[k].length === 6 || src[k].length === 8))
                    next[k] = "#" + src[k];
            }
            root.c = next;
        } catch (e) {}
    }

    FileView {
        id: schemeFile
        path: root.schemePath
        watchChanges: true
        blockLoading: true
        onLoaded: root.parseScheme(text())
        onFileChanged: {
            reload();
            root.parseScheme(text());
        }
    }

    // ── Overlay state machine ─────────────────────────────────────────────────
    property bool open: false
    // Views: "search" | "detail" | "locked" | "unregistered" | "add" | "generate" | "edit"
    property string view: "search"
    property string requestedView: "search"
    property bool busy: false
    property string statusText: ""
    property bool statusIsError: false

    property var entries: []
    property var folders: []
    property var selectedEntry: null
    property var entryActions: []
    property bool confirmDelete: false

    property string genStyle: "strong24"
    property string genPassword: ""
    property bool genReveal: false
    property bool addReveal: false
    property bool editReveal: false
    property var lastSaved: null

    readonly property var genStyles: [
        {id: "strong24", label: "24 chars", key: "1"},
        {id: "strong32", label: "32 chars", key: "2"},
        {id: "alnum20", label: "Alphanumeric", key: "3"},
        {id: "dice4", label: "4 words", key: "4"},
        {id: "dice6", label: "6 words", key: "5"}
    ]

    readonly property var targetScreen: {
        const focused = Hyprland.focusedMonitor;
        if (focused) {
            for (let i = 0; i < Quickshell.screens.length; i++) {
                if (Quickshell.screens[i].name === focused.name)
                    return Quickshell.screens[i];
            }
        }
        return Quickshell.screens[0] || null;
    }

    readonly property var filteredEntries: {
        const q = (searchInput.text || "").toLowerCase().trim();
        if (!q) return root.entries;
        const tokens = q.split(/\s+/).filter(Boolean);
        const out = [];
        for (let i = 0; i < root.entries.length; i++) {
            const e = root.entries[i];
            const hay = ((e.name || "") + " " + (e.username || "") + " " + (e.folder || "")).toLowerCase();
            let ok = true;
            for (let t = 0; t < tokens.length; t++) {
                if (hay.indexOf(tokens[t]) === -1) {
                    ok = false;
                    break;
                }
            }
            if (ok) out.push(e);
        }
        return out;
    }

    onFilteredEntriesChanged: {
        entryList.currentIndex = 0;
    }

    function setStatus(msg, isErr) {
        statusText = msg || "";
        statusIsError = !!isErr;
        if (msg && !isErr) statusTimer.restart();
    }

    function closeOverlay() {
        open = false;
        confirmDelete = false;
        unlockInput.text = "";
        searchInput.text = "";
        addPass.text = "";
        editPass.text = "";
        genPassword = "";
        genReveal = false;
        lastSaved = null;
        statusText = "";
        statusIsError = false;
    }

    function openInMode(mode) {
        requestedView = mode || "search";
        confirmDelete = false;
        lastSaved = null;
        statusText = "";
        statusIsError = false;
        searchInput.text = "";
        open = true;
        if (requestedView === "generate") {
            view = "generate";
            runApi("generate", [genStyle], null);
        } else {
            runApi("state", [], null);
        }
        focusCurrentInput();
    }

    function toggleOverlay(mode) {
        const want = mode || "search";
        if (open && (view === want || (want === "search" && (view === "locked" || view === "unregistered")))) {
            closeOverlay();
        } else {
            openInMode(want);
        }
    }

    function goBack() {
        confirmDelete = false;
        lastSaved = null;
        if (view === "detail" || view === "add" || view === "generate" || view === "edit") {
            if (entries.length > 0) view = "search";
            else closeOverlay();
        } else {
            closeOverlay();
        }
    }

    function focusCurrentInput() {
        Qt.callLater(() => {
            if (!root.open) return;
            if (root.view === "search") searchInput.forceActiveFocus();
            else if (root.view === "locked") unlockInput.forceActiveFocus();
            else if (root.view === "detail") actionList.forceActiveFocus();
            else if (root.view === "add") addName.forceActiveFocus();
            else if (root.view === "edit") editPass.forceActiveFocus();
            else drawerKeyScope.forceActiveFocus();
        });
    }

    onViewChanged: focusCurrentInput()

    // ── Backend RPC Runner ────────────────────────────────────────────────────
    property string apiOp: ""
    property var apiArgs: []
    property string apiStdin: ""

    function runApi(op, args, stdinObj) {
        if (apiProc.running) return;
        apiOp = op;
        apiArgs = args || [];
        apiStdin = stdinObj !== null && stdinObj !== undefined ? JSON.stringify(stdinObj) + "\n" : "";
        busy = true;
        apiProc.running = true;
    }

    function runDetachedApi(args, stdinObj) {
        if (stdinObj !== null && stdinObj !== undefined) {
            detachedStdin = JSON.stringify(stdinObj) + "\n";
            detachedArgs = args;
            detachedProc.running = true;
        } else {
            Quickshell.execDetached([root.backendBin, "--api"].concat(args));
        }
    }

    function activeEntry() {
        if (view === "detail" || view === "edit") return selectedEntry;
        return filteredEntries[entryList.currentIndex] || null;
    }

    function execEntryDirect(actionName) {
        const item = activeEntry();
        if (!item) return;
        if (actionName === "edit_entry") {
            selectedEntry = item;
            editPass.text = "";
            editReveal = false;
            view = "edit";
            return;
        }
        closeOverlay();
        runDetachedApi(["exec", item.id, actionName], null);
    }

    function openEntryDetail(item) {
        if (!item) return;
        selectedEntry = item;
        entryActions = [];
        confirmDelete = false;
        view = "detail";
        runApi("entry", [item.id], null);
    }

    function activateDetailAction(act) {
        if (!act || !selectedEntry) return;
        if (act.kind === "delete") {
            confirmDelete = true;
            return;
        }
        if (act.kind === "edit") {
            editPass.text = "";
            editReveal = false;
            view = "edit";
            return;
        }
        const eid = selectedEntry.id;
        const idx = act.index;
        closeOverlay();
        runDetachedApi(["exec", eid, "index", String(idx)], null);
    }

    function activateDetailByNumber(n) {
        if (view !== "detail") return;
        const idx = n - 1;
        if (idx >= 0 && idx < entryActions.length)
            activateDetailAction(entryActions[idx]);
    }

    function selectGenStyleByNumber(n) {
        if (view !== "generate") return;
        const idx = n - 1;
        if (idx >= 0 && idx < genStyles.length) {
            genStyle = genStyles[idx].id;
            runApi("generate", [genStyle], null);
        }
    }

    function submitUnlock() {
        const pw = unlockInput.text;
        if (!pw) {
            setStatus("Enter your master password.", true);
            return;
        }
        unlockInput.text = "";
        setStatus("Unlocking vault…", false);
        runApi("unlock", [], {password: pw});
    }

    function submitAddEntry() {
        const name = addName.text.trim();
        const user = addUser.text.trim();
        const pw = addPass.text;
        const uri = addUri.text.trim();
        const folder = addFolder.text.trim();
        const notes = addNotes.text;
        if (!name) {
            setStatus("Entry name is required.", true);
            addName.forceActiveFocus();
            return;
        }
        if (!pw) {
            setStatus("Password is required (press Alt+G to generate).", true);
            addPass.forceActiveFocus();
            return;
        }
        lastSaved = {name: name, username: user, password: pw};
        setStatus("Saving to Bitwarden…", false);
        runApi("add", [], {name: name, username: user, password: pw, uri: uri, folder: folder, notes: notes});
    }

    function submitEditPassword() {
        if (!selectedEntry) return;
        const pw = editPass.text;
        if (!pw) {
            setStatus("Enter a new password or press Alt+G to generate.", true);
            return;
        }
        editPass.text = "";
        setStatus("Updating entry…", false);
        runApi("update-password", [selectedEntry.id], {password: pw});
    }

    function clearAddForm() {
        addName.text = "";
        addUser.text = "";
        addPass.text = "";
        addUri.text = "";
        addFolder.text = "";
        addNotes.text = "";
        addReveal = false;
        lastSaved = null;
    }

    Process {
        id: apiProc
        stdinEnabled: true
        command: [root.backendBin, "--api", root.apiOp].concat(root.apiArgs)
        onStarted: {
            if (root.apiStdin.length > 0) {
                write(root.apiStdin);
                root.apiStdin = "";
            }
        }
        stdout: StdioCollector {
            onStreamFinished: {
                root.busy = false;
                let res = null;
                try { res = JSON.parse(text); } catch (e) {}
                if (!res) {
                    root.setStatus("Vault backend unavailable.", true);
                    return;
                }
                const op = root.apiOp;
                if (op === "state") {
                    if (res.state === "unlocked") {
                        root.entries = res.entries || [];
                        root.folders = res.folders || [];
                        if (root.requestedView === "add") {
                            root.clearAddForm();
                            root.view = "add";
                        } else {
                            root.view = "search";
                        }
                    } else if (res.state === "unregistered") {
                        root.view = "unregistered";
                    } else {
                        root.view = "locked";
                    }
                    root.focusCurrentInput();
                } else if (op === "unlock") {
                    if (res.ok && res.state === "unlocked") {
                        root.entries = res.entries || [];
                        root.folders = res.folders || [];
                        root.setStatus("", false);
                        if (root.requestedView === "add") {
                            root.clearAddForm();
                            root.view = "add";
                        } else {
                            root.view = "search";
                        }
                    } else if (res.state === "unregistered") {
                        root.view = "unregistered";
                        root.setStatus(res.error || "Registration required.", true);
                    } else {
                        root.view = "locked";
                        root.setStatus(res.error || "Wrong master password.", true);
                    }
                    root.focusCurrentInput();
                } else if (op === "entry") {
                    if (res.ok) {
                        root.entryActions = res.actions || [];
                        actionList.currentIndex = 0;
                        root.focusCurrentInput();
                    } else {
                        root.setStatus(res.error || "Could not load entry.", true);
                        root.view = "search";
                    }
                } else if (op === "sync") {
                    if (res.ok) {
                        root.entries = res.entries || [];
                        root.folders = res.folders || [];
                        root.setStatus("Vault synced (" + root.entries.length + " entries)", false);
                    } else {
                        root.setStatus(res.error || "Sync failed.", true);
                    }
                } else if (op === "lock") {
                    root.entries = [];
                    root.selectedEntry = null;
                    root.view = "locked";
                    root.setStatus("Vault locked", false);
                } else if (op === "generate") {
                    if (res.ok && res.password) {
                        if (root.view === "add") {
                            addPass.text = res.password;
                            root.setStatus("Generated strong password", false);
                        } else if (root.view === "edit") {
                            editPass.text = res.password;
                            root.setStatus("Generated password — press Ctrl+Enter to save", false);
                        } else {
                            root.genPassword = res.password;
                        }
                    } else {
                        root.setStatus(res.error || "Generate failed.", true);
                    }
                } else if (op === "add") {
                    if (res.ok) {
                        root.entries = res.entries || [];
                        root.folders = res.folders || [];
                        root.setStatus(res.message || "Saved to Bitwarden", false);
                        addName.text = "";
                        addUser.text = "";
                        addPass.text = "";
                        addUri.text = "";
                        addFolder.text = "";
                        addNotes.text = "";
                    } else {
                        root.lastSaved = null;
                        root.setStatus(res.error || "Could not save entry.", true);
                    }
                } else if (op === "update-password") {
                    if (res.ok) {
                        root.setStatus(res.message || "Password updated & copied", false);
                        root.view = "search";
                    } else {
                        root.setStatus(res.error || "Update failed.", true);
                    }
                } else if (op === "delete") {
                    if (res.ok) {
                        root.entries = res.entries || [];
                        root.folders = res.folders || [];
                        root.selectedEntry = null;
                        root.confirmDelete = false;
                        root.view = "search";
                        root.setStatus("Entry deleted", false);
                    } else {
                        root.setStatus(res.error || "Delete failed.", true);
                    }
                }
            }
        }
    }

    property var detachedArgs: []
    property string detachedStdin: ""
    Process {
        id: detachedProc
        stdinEnabled: true
        command: [root.backendBin, "--api"].concat(root.detachedArgs)
        onStarted: {
            if (root.detachedStdin.length > 0) {
                write(root.detachedStdin);
                root.detachedStdin = "";
            }
        }
    }

    Timer {
        id: statusTimer
        interval: 3500
        onTriggered: {
            if (!root.statusIsError) root.statusText = "";
        }
    }

    // ── Hyprland GlobalShortcuts & Quickshell IPC ─────────────────────────────
    GlobalShortcut {
        appid: "bitwarden-overlay"
        name: "toggle"
        description: "Toggle Bitwarden vault overlay"
        onPressed: root.toggleOverlay("search")
    }

    GlobalShortcut {
        appid: "bitwarden-overlay"
        name: "add"
        description: "Add new Bitwarden login"
        onPressed: root.toggleOverlay("add")
    }

    GlobalShortcut {
        appid: "bitwarden-overlay"
        name: "generate"
        description: "Open Bitwarden password generator"
        onPressed: root.toggleOverlay("generate")
    }

    IpcHandler {
        target: "vault"
        function toggle(): void { root.toggleOverlay("search"); }
        function open(): void { root.openInMode("search"); }
        function add(): void { root.openInMode("add"); }
        function generate(): void { root.openInMode("generate"); }
        function sync(): void {
            if (root.open) root.runApi("sync", [], null);
            else root.runDetachedApi(["sync"], null);
        }
        function lock(): void {
            if (root.open) root.runApi("lock", [], null);
            else root.runDetachedApi(["lock"], null);
        }
        function setup(): void {
            root.closeOverlay();
            root.runDetachedApi(["setup"], null);
        }
        function close(): void { root.closeOverlay(); }
    }

    // ── Reusable keycap badge ─────────────────────────────────────────────────
    component KeyCap: Rectangle {
        id: kc
        property string keys: ""
        property bool onPrimary: false
        visible: keys !== ""
        implicitHeight: 22
        implicitWidth: kcTxt.implicitWidth + 12
        radius: 7
        color: onPrimary
            ? Qt.rgba(Qt.color(root.c.onPrimary).r, Qt.color(root.c.onPrimary).g, Qt.color(root.c.onPrimary).b, 0.16)
            : root.c.surfaceContainerHighest
        Text {
            id: kcTxt
            anchors.centerIn: parent
            text: kc.keys
            font.family: root.monoFont
            font.pixelSize: 11
            font.weight: Font.Medium
            color: kc.onPrimary ? root.c.onPrimary : root.c.onSurfaceVariant
        }
    }

    // ── Reusable Caelestia pill button component ──────────────────────────────
    component PillButton: Rectangle {
        id: btn
        property string label: ""
        property string icon: ""
        property string hint: ""
        property bool primary: false
        property bool danger: false
        property bool compact: false
        signal clicked()

        readonly property color fillIdle: danger ? root.c.errorContainer
            : primary ? root.c.primary
            : root.c.surfaceContainerHigh
        readonly property color fgCol: danger ? root.c.onErrorContainer
            : primary ? root.c.onPrimary
            : root.c.onSurface

        implicitHeight: compact ? 36 : 44
        implicitWidth: btnRow.implicitWidth + (compact ? 24 : 32)
        radius: height / 2
        color: fillIdle
        opacity: btnMouse.pressed ? 0.82 : 1.0

        Rectangle {
            anchors.fill: parent
            radius: parent.radius
            color: btn.fgCol
            opacity: btnMouse.containsMouse ? 0.10 : 0.0
            Behavior on opacity { NumberAnimation { duration: 120 } }
        }

        Row {
            id: btnRow
            anchors.centerIn: parent
            spacing: 7
            Text {
                visible: btn.icon !== ""
                anchors.verticalCenter: parent.verticalCenter
                text: btn.icon
                font.family: root.monoFont
                font.pixelSize: btn.compact ? 14 : 16
                color: btn.fgCol
            }
            Text {
                visible: btn.label !== ""
                anchors.verticalCenter: parent.verticalCenter
                text: btn.label
                font.family: root.uiFont
                font.pixelSize: btn.compact ? 14 : 15
                font.weight: btn.primary ? Font.Medium : Font.Normal
                color: btn.fgCol
            }
            KeyCap {
                visible: btn.hint !== ""
                anchors.verticalCenter: parent.verticalCenter
                keys: btn.hint
                onPrimary: btn.primary
            }
        }

        MouseArea {
            id: btnMouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: btn.clicked()
        }
    }

    // ── Reusable Material You pill text field ─────────────────────────────────
    component FormField: Rectangle {
        id: ff
        property string placeholder: ""
        property alias text: input.text
        property alias inputItem: input
        property bool isPassword: false
        property bool reveal: false
        property string leadingIcon: ""
        property Item nextField: null
        property Item prevField: null
        signal accepted()

        function forceActiveFocus() { input.forceActiveFocus(); }

        Layout.fillWidth: true
        implicitHeight: 52
        radius: 16
        color: root.c.surfaceContainer
        border.width: input.activeFocus ? 1.5 : 1
        border.color: input.activeFocus ? root.c.primary : Qt.rgba(
            Qt.color(root.c.outlineVariant).r,
            Qt.color(root.c.outlineVariant).g,
            Qt.color(root.c.outlineVariant).b,
            0.45
        )
        Behavior on border.color { ColorAnimation { duration: 140 } }

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 16
            anchors.rightMargin: 14
            spacing: 12

            Text {
                visible: ff.leadingIcon !== ""
                text: ff.leadingIcon
                font.family: root.monoFont
                font.pixelSize: 16
                color: input.activeFocus ? root.c.primary : root.c.onSurfaceVariant
            }

            Item {
                Layout.fillWidth: true
                Layout.fillHeight: true

                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    anchors.left: parent.left
                    anchors.right: parent.right
                    text: ff.placeholder
                    font.family: root.uiFont
                    font.pixelSize: 15
                    color: root.c.outline
                    elide: Text.ElideRight
                    visible: input.text.length === 0
                }

                TextInput {
                    id: input
                    anchors.verticalCenter: parent.verticalCenter
                    anchors.left: parent.left
                    anchors.right: parent.right
                    color: root.c.onSurface
                    selectionColor: root.c.primaryContainer
                    selectedTextColor: root.c.onPrimaryContainer
                    font.family: ff.isPassword && !ff.reveal ? root.monoFont : root.uiFont
                    font.pixelSize: 15
                    echoMode: ff.isPassword && !ff.reveal ? TextInput.Password : TextInput.Normal
                    passwordCharacter: "•"
                    clip: true
                    onAccepted: ff.accepted()
                    Keys.onEscapePressed: root.goBack()
                    Keys.onTabPressed: {
                        if (ff.nextField) ff.nextField.forceActiveFocus();
                    }
                    Keys.onBacktabPressed: {
                        if (ff.prevField) ff.prevField.forceActiveFocus();
                    }
                }
            }
        }
    }

    // ── Main Wayland Layer-Shell Overlay Window ───────────────────────────────
    PanelWindow {
        id: overlayWindow
        screen: root.targetScreen
        visible: root.open || drawer.offsetScale < 0.995
        anchors { top: true; bottom: true; left: true; right: true }
        exclusionMode: ExclusionMode.Ignore
        WlrLayershell.layer: WlrLayer.Overlay
        WlrLayershell.namespace: "caelestia-bitwarden"
        WlrLayershell.keyboardFocus: root.open ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None
        color: "transparent"

        // ── Window-level keyboard shortcuts (work regardless of focus!) ───────
        Shortcut { sequence: "Escape"; enabled: root.open; context: Qt.WindowShortcut; onActivated: root.goBack() }

        // Entry direct actions (Search + Detail views)
        Shortcut { sequence: "Alt+1"; enabled: root.open && (root.view === "search" || root.view === "detail"); context: Qt.WindowShortcut; onActivated: root.execEntryDirect("autotype") }
        Shortcut { sequence: "Alt+2"; enabled: root.open && (root.view === "search" || root.view === "detail"); context: Qt.WindowShortcut; onActivated: root.execEntryDirect("type_password") }
        Shortcut { sequence: "Alt+3"; enabled: root.open && (root.view === "search" || root.view === "detail"); context: Qt.WindowShortcut; onActivated: root.execEntryDirect("type_username") }
        Shortcut { sequence: "Alt+4"; enabled: root.open && (root.view === "search" || root.view === "detail"); context: Qt.WindowShortcut; onActivated: root.execEntryDirect("type_totp") }
        Shortcut { sequence: "Alt+C"; enabled: root.open && (root.view === "search" || root.view === "detail"); context: Qt.WindowShortcut; onActivated: root.execEntryDirect("copy_password") }
        Shortcut { sequence: "Alt+U"; enabled: root.open && (root.view === "search" || root.view === "detail"); context: Qt.WindowShortcut; onActivated: root.execEntryDirect("copy_username") }
        Shortcut { sequence: "Alt+T"; enabled: root.open && (root.view === "search" || root.view === "detail"); context: Qt.WindowShortcut; onActivated: root.execEntryDirect("copy_totp") }
        Shortcut { sequence: "Alt+E"; enabled: root.open && (root.view === "search" || root.view === "detail"); context: Qt.WindowShortcut; onActivated: root.execEntryDirect("edit_entry") }

        // Vault mode switches (Search + Detail)
        Shortcut {
            sequence: "Alt+N"
            enabled: root.open && (root.view === "search" || root.view === "detail")
            context: Qt.WindowShortcut
            onActivated: { root.clearAddForm(); root.view = "add"; }
        }
        Shortcut {
            sequence: "Alt+G"
            enabled: root.open && (root.view === "search" || root.view === "detail" || root.view === "add" || root.view === "edit")
            context: Qt.WindowShortcut
            onActivated: {
                if (root.view === "add" || root.view === "edit") {
                    root.runApi("generate", ["strong24"], null);
                } else {
                    root.view = "generate";
                    root.runApi("generate", [root.genStyle], null);
                }
            }
        }
        Shortcut {
            sequence: "Alt+S"
            enabled: root.open && (root.view === "search" || root.view === "detail")
            context: Qt.WindowShortcut
            onActivated: { root.setStatus("Syncing vault…", false); root.runApi("sync", [], null); }
        }
        Shortcut {
            sequence: "Alt+L"
            enabled: root.open && (root.view === "search" || root.view === "detail")
            context: Qt.WindowShortcut
            onActivated: root.runApi("lock", [], null)
        }

        // Form helpers (Add + Edit)
        Shortcut {
            sequence: "Alt+R"
            enabled: root.open && (root.view === "add" || root.view === "edit")
            context: Qt.WindowShortcut
            onActivated: {
                if (root.view === "add") root.addReveal = !root.addReveal;
                else root.editReveal = !root.editReveal;
            }
        }
        Shortcut {
            sequence: "Ctrl+Return"
            enabled: root.open && (root.view === "add" || root.view === "edit")
            context: Qt.WindowShortcut
            onActivated: {
                if (root.view === "add") root.submitAddEntry();
                else root.submitEditPassword();
            }
        }
        Shortcut {
            sequence: "Alt+T"
            enabled: root.open && root.view === "edit" && !!root.selectedEntry
            context: Qt.WindowShortcut
            onActivated: {
                const eid = root.selectedEntry.id;
                root.closeOverlay();
                root.runDetachedApi(["edit-terminal", eid], null);
            }
        }

        // Detail view instant 1-9 & vim nav shortcuts
        Shortcut { sequence: "1"; enabled: root.open && (root.view === "detail" || root.view === "generate"); context: Qt.WindowShortcut; onActivated: root.view === "detail" ? root.activateDetailByNumber(1) : root.selectGenStyleByNumber(1) }
        Shortcut { sequence: "2"; enabled: root.open && (root.view === "detail" || root.view === "generate"); context: Qt.WindowShortcut; onActivated: root.view === "detail" ? root.activateDetailByNumber(2) : root.selectGenStyleByNumber(2) }
        Shortcut { sequence: "3"; enabled: root.open && (root.view === "detail" || root.view === "generate"); context: Qt.WindowShortcut; onActivated: root.view === "detail" ? root.activateDetailByNumber(3) : root.selectGenStyleByNumber(3) }
        Shortcut { sequence: "4"; enabled: root.open && (root.view === "detail" || root.view === "generate"); context: Qt.WindowShortcut; onActivated: root.view === "detail" ? root.activateDetailByNumber(4) : root.selectGenStyleByNumber(4) }
        Shortcut { sequence: "5"; enabled: root.open && (root.view === "detail" || root.view === "generate"); context: Qt.WindowShortcut; onActivated: root.view === "detail" ? root.activateDetailByNumber(5) : root.selectGenStyleByNumber(5) }
        Shortcut { sequence: "6"; enabled: root.open && root.view === "detail"; context: Qt.WindowShortcut; onActivated: root.activateDetailByNumber(6) }
        Shortcut { sequence: "7"; enabled: root.open && root.view === "detail"; context: Qt.WindowShortcut; onActivated: root.activateDetailByNumber(7) }
        Shortcut { sequence: "8"; enabled: root.open && root.view === "detail"; context: Qt.WindowShortcut; onActivated: root.activateDetailByNumber(8) }
        Shortcut { sequence: "9"; enabled: root.open && root.view === "detail"; context: Qt.WindowShortcut; onActivated: root.activateDetailByNumber(9) }
        Shortcut { sequence: "Backspace"; enabled: root.open && root.view === "detail"; context: Qt.WindowShortcut; onActivated: root.goBack() }

        // Generator view single-key actions
        Shortcut { sequence: "R"; enabled: root.open && root.view === "generate"; context: Qt.WindowShortcut; onActivated: root.runApi("generate", [root.genStyle], null) }
        Shortcut { sequence: "V"; enabled: root.open && root.view === "generate"; context: Qt.WindowShortcut; onActivated: root.genReveal = !root.genReveal }
        Shortcut {
            sequence: "C"
            enabled: root.open && root.view === "generate"
            context: Qt.WindowShortcut
            onActivated: {
                const pw = root.genPassword;
                if (!pw) return;
                root.closeOverlay();
                root.runDetachedApi(["copy-literal"], {text: pw, clear_after: 45});
            }
        }
        Shortcut {
            sequence: "Return"
            enabled: root.open && root.view === "generate"
            context: Qt.WindowShortcut
            onActivated: {
                const pw = root.genPassword;
                if (!pw) return;
                root.closeOverlay();
                root.runDetachedApi(["copy-literal"], {text: pw, clear_after: 45});
            }
        }
        Shortcut {
            sequence: "T"
            enabled: root.open && root.view === "generate"
            context: Qt.WindowShortcut
            onActivated: {
                const pw = root.genPassword;
                if (!pw) return;
                root.closeOverlay();
                root.runDetachedApi(["type-literal"], {text: pw});
            }
        }
        Shortcut {
            sequence: "S"
            enabled: root.open && root.view === "generate" && root.entries.length > 0
            context: Qt.WindowShortcut
            onActivated: {
                const pw = root.genPassword;
                root.clearAddForm();
                addPass.text = pw;
                root.view = "add";
            }
        }

        // Subtle scrim + click-outside-to-dismiss
        Rectangle {
            anchors.fill: parent
            color: "#000000"
            opacity: (1 - drawer.offsetScale) * 0.24
            MouseArea {
                anchors.fill: parent
                onClicked: root.closeOverlay()
            }
        }

        // Bottom-anchored Caelestia Material You drawer (generous scale!)
        Rectangle {
            id: drawer
            property real offsetScale: root.open ? 0 : 1
            Behavior on offsetScale {
                NumberAnimation {
                    duration: 210
                    easing.type: Easing.OutCubic
                }
            }

            readonly property int contentPadding: 24
            width: Math.min(780, parent.width - 56)
            implicitHeight: Math.min(drawerColumn.implicitHeight + contentPadding * 2, parent.height - 64)
            Behavior on implicitHeight {
                NumberAnimation {
                    duration: 170
                    easing.type: Easing.OutCubic
                }
            }

            anchors.horizontalCenter: parent.horizontalCenter
            anchors.bottom: parent.bottom
            anchors.bottomMargin: 18 - (implicitHeight + 36) * offsetScale
            opacity: 1 - offsetScale

            radius: 30
            color: root.c.surface
            border.width: 1
            border.color: Qt.rgba(
                Qt.color(root.c.outlineVariant).r,
                Qt.color(root.c.outlineVariant).g,
                Qt.color(root.c.outlineVariant).b,
                0.42
            )

            MouseArea { anchors.fill: parent }

            FocusScope {
                id: drawerKeyScope
                anchors.fill: parent
            }

            ColumnLayout {
                id: drawerColumn
                anchors {
                    left: parent.left
                    right: parent.right
                    top: parent.top
                    margins: drawer.contentPadding
                }
                spacing: 16

                // ── Top Header Row ────────────────────────────────────────────
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12

                    PillButton {
                        visible: root.view === "detail" || root.view === "add" || root.view === "generate" || root.view === "edit"
                        icon: "󰁍"
                        label: "Back"
                        hint: "Esc"
                        compact: true
                        onClicked: root.goBack()
                    }

                    Rectangle {
                        width: 38
                        height: 38
                        radius: 19
                        color: root.c.primaryContainer
                        Text {
                            anchors.centerIn: parent
                            text: root.view === "locked" ? "󰌾" : "󰌋"
                            font.family: root.monoFont
                            font.pixelSize: 18
                            color: root.c.onPrimaryContainer
                        }
                    }

                    Text {
                        text: root.view === "add" ? "New Login"
                            : root.view === "generate" ? "Password Generator"
                            : root.view === "edit" ? ("Edit · " + (root.selectedEntry ? root.selectedEntry.name : ""))
                            : root.view === "detail" ? (root.selectedEntry ? root.selectedEntry.name : "Entry")
                            : root.view === "locked" ? "Bitwarden Locked"
                            : root.view === "unregistered" ? "Connect Bitwarden"
                            : "Bitwarden"
                        font.family: root.uiFont
                        font.pixelSize: 19
                        font.weight: Font.Medium
                        color: root.c.onSurface
                        elide: Text.ElideRight
                        Layout.maximumWidth: 280
                    }

                    Rectangle {
                        visible: root.view === "search"
                        implicitHeight: 26
                        implicitWidth: countTxt.implicitWidth + 16
                        radius: 13
                        color: root.c.surfaceContainerHigh
                        Text {
                            id: countTxt
                            anchors.centerIn: parent
                            text: root.filteredEntries.length + (searchInput.text ? ("/" + root.entries.length) : "")
                            font.family: root.monoFont
                            font.pixelSize: 13
                            color: root.c.onSurfaceVariant
                        }
                    }

                    Item { Layout.fillWidth: true }

                    // Quick mode pills with visible keybind hints
                    Row {
                        visible: root.view === "search"
                        spacing: 8
                        PillButton {
                            icon: "＋"
                            label: "New"
                            hint: "Alt+N"
                            compact: true
                            primary: true
                            onClicked: {
                                root.clearAddForm();
                                root.view = "add";
                            }
                        }
                        PillButton {
                            icon: "󰢁"
                            label: "Gen"
                            hint: "Alt+G"
                            compact: true
                            onClicked: {
                                root.view = "generate";
                                root.runApi("generate", [root.genStyle], null);
                            }
                        }
                        PillButton {
                            icon: "󰑓"
                            hint: "Alt+S"
                            compact: true
                            onClicked: {
                                root.setStatus("Syncing vault…", false);
                                root.runApi("sync", [], null);
                            }
                        }
                        PillButton {
                            icon: "󰌾"
                            hint: "Alt+L"
                            compact: true
                            onClicked: root.runApi("lock", [], null)
                        }
                    }
                }

                // ── Status Banner ─────────────────────────────────────────────
                Rectangle {
                    visible: root.statusText !== ""
                    Layout.fillWidth: true
                    implicitHeight: statusLabel.implicitHeight + 18
                    radius: 14
                    color: root.statusIsError ? root.c.errorContainer : root.c.surfaceContainerHigh
                    Text {
                        id: statusLabel
                        anchors {
                            left: parent.left
                            right: parent.right
                            verticalCenter: parent.verticalCenter
                            leftMargin: 16
                            rightMargin: 16
                        }
                        text: root.statusText
                        font.family: root.uiFont
                        font.pixelSize: 14
                        color: root.statusIsError ? root.c.onErrorContainer : root.c.primary
                        wrapMode: Text.WordWrap
                    }
                }

                // ══════════════════════════════════════════════════════════════
                // VIEW 1: SEARCH VAULT
                // ══════════════════════════════════════════════════════════════
                ColumnLayout {
                    visible: root.view === "search"
                    Layout.fillWidth: true
                    spacing: 14

                    Item {
                        Layout.fillWidth: true
                        implicitHeight: root.filteredEntries.length > 0
                            ? Math.min(7, root.filteredEntries.length) * 72 - 6
                            : 132

                        ListView {
                            id: entryList
                            anchors.fill: parent
                            clip: true
                            spacing: 6
                            boundsBehavior: Flickable.StopAtBounds
                            model: root.view === "search" ? root.filteredEntries : []
                            currentIndex: 0
                            preferredHighlightBegin: 0
                            preferredHighlightEnd: height
                            highlightRangeMode: ListView.ApplyRange
                            highlightFollowsCurrentItem: false

                            // Signature Caelestia gliding highlight pill
                            highlight: Rectangle {
                                radius: 18
                                color: root.c.onSurface
                                opacity: 0.08
                                y: entryList.currentItem ? entryList.currentItem.y : 0
                                width: entryList.width
                                height: entryList.currentItem ? entryList.currentItem.height : 66
                                Behavior on y {
                                    NumberAnimation {
                                        duration: 140
                                        easing.type: Easing.OutCubic
                                    }
                                }
                            }

                            Controls.ScrollBar.vertical: Controls.ScrollBar {
                                implicitWidth: 5
                                padding: 0
                                background: Item {}
                                contentItem: Rectangle {
                                    implicitWidth: 5
                                    radius: 3
                                    color: root.c.outlineVariant
                                    opacity: parent.size < 1 ? 0.85 : 0
                                }
                            }

                            delegate: Item {
                                id: rowDelegate
                                required property var modelData
                                required property int index
                                readonly property bool isCurrent: ListView.isCurrentItem

                                width: entryList.width
                                height: 66

                                MouseArea {
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onEntered: entryList.currentIndex = rowDelegate.index
                                    onClicked: root.openEntryDetail(rowDelegate.modelData)
                                }

                                RowLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: 14
                                    anchors.rightMargin: 14
                                    spacing: 14

                                    Rectangle {
                                        Layout.preferredWidth: 44
                                        Layout.preferredHeight: 44
                                        radius: 14
                                        color: rowDelegate.isCurrent ? root.c.primaryContainer : root.c.surfaceContainerHigh
                                        Behavior on color { ColorAnimation { duration: 130 } }

                                        Text {
                                            anchors.centerIn: parent
                                            text: ((rowDelegate.modelData.name || "?").charAt(0) || "?").toUpperCase()
                                            font.family: root.uiFont
                                            font.pixelSize: 18
                                            font.weight: Font.Medium
                                            color: rowDelegate.isCurrent ? root.c.onPrimaryContainer : root.c.primary
                                        }
                                    }

                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 2
                                        Text {
                                            text: rowDelegate.modelData.name || ""
                                            font.family: root.uiFont
                                            font.pixelSize: 16
                                            font.weight: Font.Medium
                                            color: root.c.onSurface
                                            elide: Text.ElideRight
                                            Layout.fillWidth: true
                                        }
                                        Text {
                                            visible: (rowDelegate.modelData.username || "") !== ""
                                            text: rowDelegate.modelData.username || ""
                                            font.family: root.uiFont
                                            font.pixelSize: 14
                                            color: root.c.onSurfaceVariant
                                            elide: Text.ElideRight
                                            Layout.fillWidth: true
                                        }
                                    }

                                    Rectangle {
                                        visible: (rowDelegate.modelData.folder || "") !== "" && !rowDelegate.isCurrent
                                        implicitHeight: 26
                                        implicitWidth: folderLbl.implicitWidth + 16
                                        radius: 13
                                        color: root.c.surfaceContainerHighest
                                        Text {
                                            id: folderLbl
                                            anchors.centerIn: parent
                                            text: rowDelegate.modelData.folder || ""
                                            font.family: root.uiFont
                                            font.pixelSize: 13
                                            color: root.c.onSurfaceVariant
                                        }
                                    }

                                    // Inline action chips with visible keybind caps on selected row
                                    Row {
                                        visible: rowDelegate.isCurrent
                                        spacing: 6
                                        PillButton {
                                            icon: "󰌌"
                                            label: "Type"
                                            hint: "Alt+2"
                                            compact: true
                                            primary: true
                                            onClicked: root.execEntryDirect("type_password")
                                        }
                                        PillButton {
                                            icon: "⇥"
                                            hint: "Alt+1"
                                            compact: true
                                            onClicked: root.execEntryDirect("autotype")
                                        }
                                        PillButton {
                                            icon: "󰆏"
                                            hint: "Alt+C"
                                            compact: true
                                            onClicked: root.execEntryDirect("copy_password")
                                        }
                                    }
                                }
                            }
                        }

                        Column {
                            anchors.centerIn: parent
                            visible: root.filteredEntries.length === 0
                            spacing: 8
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                text: root.busy ? "Loading vault…" : (searchInput.text ? "No matching entries" : "Vault is empty")
                                font.family: root.uiFont
                                font.pixelSize: 16
                                color: root.c.onSurfaceVariant
                            }
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                visible: !root.busy
                                text: "Press Alt+N to add a new login"
                                font.family: root.uiFont
                                font.pixelSize: 14
                                color: root.c.outline
                            }
                        }
                    }

                    // Readable keybind strip
                    Flow {
                        Layout.fillWidth: true
                        spacing: 12
                        Repeater {
                            model: [
                                {k: "↵", l: "Actions"},
                                {k: "Alt+1", l: "User⇥Pass"},
                                {k: "Alt+2", l: "Type"},
                                {k: "Alt+3", l: "User"},
                                {k: "Alt+C", l: "Copy"},
                                {k: "Alt+T", l: "TOTP"},
                                {k: "Alt+E", l: "Edit"}
                            ]
                            delegate: Row {
                                required property var modelData
                                spacing: 5
                                KeyCap { keys: modelData.k; anchors.verticalCenter: parent.verticalCenter }
                                Text {
                                    text: modelData.l
                                    font.family: root.uiFont
                                    font.pixelSize: 13
                                    color: root.c.onSurfaceVariant
                                    anchors.verticalCenter: parent.verticalCenter
                                }
                            }
                        }
                    }

                    // Signature Caelestia bottom full-pill SearchBar (58px tall)
                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 58
                        radius: height / 2
                        color: root.c.surfaceContainer
                        border.width: searchInput.activeFocus ? 1.5 : 0
                        border.color: Qt.rgba(
                            Qt.color(root.c.primary).r,
                            Qt.color(root.c.primary).g,
                            Qt.color(root.c.primary).b,
                            0.5
                        )

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 22
                            anchors.rightMargin: 16
                            spacing: 14

                            Text {
                                text: "󰍉"
                                font.family: root.monoFont
                                font.pixelSize: 19
                                color: root.c.onSurfaceVariant
                            }

                            Item {
                                Layout.fillWidth: true
                                Layout.fillHeight: true

                                Text {
                                    anchors.verticalCenter: parent.verticalCenter
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    text: "Search passwords, usernames, folders…"
                                    font.family: root.uiFont
                                    font.pixelSize: 16
                                    color: root.c.outline
                                    visible: searchInput.text.length === 0
                                }

                                TextInput {
                                    id: searchInput
                                    anchors.verticalCenter: parent.verticalCenter
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    color: root.c.onSurface
                                    selectionColor: root.c.primaryContainer
                                    selectedTextColor: root.c.onPrimaryContainer
                                    font.family: root.uiFont
                                    font.pixelSize: 16
                                    clip: true

                                    onAccepted: {
                                        const item = root.filteredEntries[entryList.currentIndex];
                                        if (item) root.openEntryDetail(item);
                                    }

                                    Keys.onUpPressed: {
                                        if (entryList.count > 0)
                                            entryList.currentIndex = (entryList.currentIndex - 1 + entryList.count) % entryList.count;
                                    }
                                    Keys.onDownPressed: {
                                        if (entryList.count > 0)
                                            entryList.currentIndex = (entryList.currentIndex + 1) % entryList.count;
                                    }
                                    Keys.onTabPressed: {
                                        if (entryList.count > 0)
                                            entryList.currentIndex = (entryList.currentIndex + 1) % entryList.count;
                                    }
                                    Keys.onBacktabPressed: {
                                        if (entryList.count > 0)
                                            entryList.currentIndex = (entryList.currentIndex - 1 + entryList.count) % entryList.count;
                                    }
                                    Keys.onPressed: event => {
                                        if (event.modifiers & Qt.ControlModifier) {
                                            if (event.key === Qt.Key_J || event.key === Qt.Key_N) {
                                                if (entryList.count > 0)
                                                    entryList.currentIndex = (entryList.currentIndex + 1) % entryList.count;
                                                event.accepted = true;
                                            } else if (event.key === Qt.Key_K || event.key === Qt.Key_P) {
                                                if (entryList.count > 0)
                                                    entryList.currentIndex = (entryList.currentIndex - 1 + entryList.count) % entryList.count;
                                                event.accepted = true;
                                            }
                                        }
                                    }
                                }
                            }

                            Rectangle {
                                visible: searchInput.text.length > 0
                                width: 32
                                height: 32
                                radius: 16
                                color: clearMouse.containsMouse ? root.c.surfaceContainerHighest : "transparent"
                                Text {
                                    anchors.centerIn: parent
                                    text: "󰅖"
                                    font.family: root.monoFont
                                    font.pixelSize: 15
                                    color: root.c.onSurfaceVariant
                                }
                                MouseArea {
                                    id: clearMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: searchInput.text = ""
                                }
                            }
                        }
                    }
                }

                // ══════════════════════════════════════════════════════════════
                // VIEW 2: ENTRY ACTION DETAIL VIEW (with 1-9 instant binds)
                // ══════════════════════════════════════════════════════════════
                ColumnLayout {
                    visible: root.view === "detail"
                    Layout.fillWidth: true
                    spacing: 12

                    RowLayout {
                        visible: !!root.selectedEntry && ((root.selectedEntry.username || "") !== "" || (root.selectedEntry.folder || "") !== "")
                        Layout.fillWidth: true
                        spacing: 10
                        Text {
                            visible: !!root.selectedEntry && (root.selectedEntry.username || "") !== ""
                            text: root.selectedEntry ? (root.selectedEntry.username || "") : ""
                            font.family: root.uiFont
                            font.pixelSize: 14
                            color: root.c.onSurfaceVariant
                        }
                        Rectangle {
                            visible: !!root.selectedEntry && (root.selectedEntry.folder || "") !== ""
                            implicitHeight: 24
                            implicitWidth: detFolderTxt.implicitWidth + 14
                            radius: 12
                            color: root.c.surfaceContainerHighest
                            Text {
                                id: detFolderTxt
                                anchors.centerIn: parent
                                text: root.selectedEntry ? (root.selectedEntry.folder || "") : ""
                                font.family: root.uiFont
                                font.pixelSize: 12
                                color: root.c.onSurfaceVariant
                            }
                        }
                    }

                    Rectangle {
                        visible: root.confirmDelete
                        Layout.fillWidth: true
                        implicitHeight: 58
                        radius: 16
                        color: root.c.errorContainer
                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 16
                            anchors.rightMargin: 12
                            spacing: 10
                            Text {
                                text: "Permanently delete this entry from Bitwarden?"
                                font.family: root.uiFont
                                font.pixelSize: 15
                                color: root.c.onErrorContainer
                                Layout.fillWidth: true
                            }
                            PillButton {
                                label: "Cancel"
                                compact: true
                                onClicked: root.confirmDelete = false
                            }
                            PillButton {
                                label: "Delete"
                                icon: "󰆴"
                                compact: true
                                danger: true
                                onClicked: {
                                    if (root.selectedEntry)
                                        root.runApi("delete", [root.selectedEntry.id], null);
                                }
                            }
                        }
                    }

                    Item {
                        Layout.fillWidth: true
                        implicitHeight: root.entryActions.length > 0
                            ? Math.min(8, root.entryActions.length) * 58 - 4
                            : 84

                        ListView {
                            id: actionList
                            anchors.fill: parent
                            clip: true
                            spacing: 4
                            focus: root.view === "detail"
                            boundsBehavior: Flickable.StopAtBounds
                            model: root.view === "detail" ? root.entryActions : []
                            currentIndex: 0
                            highlightFollowsCurrentItem: false

                            highlight: Rectangle {
                                radius: 16
                                color: root.c.onSurface
                                opacity: 0.08
                                y: actionList.currentItem ? actionList.currentItem.y : 0
                                width: actionList.width
                                height: actionList.currentItem ? actionList.currentItem.height : 54
                                Behavior on y {
                                    NumberAnimation { duration: 130; easing.type: Easing.OutCubic }
                                }
                            }

                            Keys.onUpPressed: { if (count > 0) currentIndex = (currentIndex - 1 + count) % count; }
                            Keys.onDownPressed: { if (count > 0) currentIndex = (currentIndex + 1) % count; }
                            Keys.onPressed: event => {
                                if (event.key === Qt.Key_J) { if (count > 0) currentIndex = (currentIndex + 1) % count; event.accepted = true; }
                                else if (event.key === Qt.Key_K) { if (count > 0) currentIndex = (currentIndex - 1 + count) % count; event.accepted = true; }
                            }
                            Keys.onReturnPressed: {
                                const act = root.entryActions[currentIndex];
                                if (act) root.activateDetailAction(act);
                            }
                            Keys.onEnterPressed: {
                                const act = root.entryActions[currentIndex];
                                if (act) root.activateDetailAction(act);
                            }

                            delegate: Item {
                                id: actRow
                                required property var modelData
                                required property int index
                                readonly property bool isCurrent: ListView.isCurrentItem

                                width: actionList.width
                                height: 54

                                MouseArea {
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onEntered: actionList.currentIndex = actRow.index
                                    onClicked: root.activateDetailAction(actRow.modelData)
                                }

                                RowLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: 14
                                    anchors.rightMargin: 16
                                    spacing: 12

                                    KeyCap {
                                        visible: actRow.index < 9
                                        keys: String(actRow.index + 1)
                                    }

                                    Text {
                                        text: actRow.modelData.label || ""
                                        font.family: root.uiFont
                                        font.pixelSize: 15
                                        font.weight: actRow.isCurrent ? Font.Medium : Font.Normal
                                        color: actRow.modelData.kind === "delete" ? root.c.error : root.c.onSurface
                                    }
                                    Text {
                                        text: actRow.modelData.detail || ""
                                        font.family: root.uiFont
                                        font.pixelSize: 14
                                        color: root.c.onSurfaceVariant
                                        elide: Text.ElideRight
                                        Layout.fillWidth: true
                                    }
                                    Text {
                                        visible: actRow.isCurrent
                                        text: "↵"
                                        font.family: root.monoFont
                                        font.pixelSize: 15
                                        color: root.c.primary
                                    }
                                }
                            }
                        }

                        Text {
                            anchors.centerIn: parent
                            visible: root.entryActions.length === 0
                            text: "Loading entry…"
                            font.family: root.uiFont
                            font.pixelSize: 15
                            color: root.c.onSurfaceVariant
                        }
                    }
                }

                // ══════════════════════════════════════════════════════════════
                // VIEW 3: INLINE LOCK SCREEN
                // ══════════════════════════════════════════════════════════════
                ColumnLayout {
                    visible: root.view === "locked"
                    Layout.fillWidth: true
                    spacing: 18

                    Column {
                        Layout.alignment: Qt.AlignHCenter
                        Layout.topMargin: 10
                        Layout.bottomMargin: 4
                        spacing: 8

                        Rectangle {
                            anchors.horizontalCenter: parent.horizontalCenter
                            width: 64
                            height: 64
                            radius: 32
                            color: root.c.primaryContainer
                            Text {
                                anchors.centerIn: parent
                                text: "󰌾"
                                font.family: root.monoFont
                                font.pixelSize: 28
                                color: root.c.onPrimaryContainer
                            }
                        }

                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            text: "Vault is locked"
                            font.family: root.uiFont
                            font.pixelSize: 20
                            font.weight: Font.Medium
                            color: root.c.onSurface
                        }

                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            text: "Enter your Bitwarden master password to unlock"
                            font.family: root.uiFont
                            font.pixelSize: 14
                            color: root.c.onSurfaceVariant
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: 58
                            radius: height / 2
                            color: root.c.surfaceContainer
                            border.width: unlockInput.activeFocus ? 1.5 : 0
                            border.color: root.c.primary

                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 22
                                anchors.rightMargin: 18
                                spacing: 12

                                Text {
                                    text: "󰌋"
                                    font.family: root.monoFont
                                    font.pixelSize: 18
                                    color: root.c.primary
                                }

                                Item {
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true

                                    Text {
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: "Master password…"
                                        font.family: root.uiFont
                                        font.pixelSize: 16
                                        color: root.c.outline
                                        visible: unlockInput.text.length === 0
                                    }

                                    TextInput {
                                        id: unlockInput
                                        anchors.verticalCenter: parent.verticalCenter
                                        anchors.left: parent.left
                                        anchors.right: parent.right
                                        color: root.c.onSurface
                                        font.family: root.monoFont
                                        font.pixelSize: 16
                                        echoMode: TextInput.Password
                                        passwordCharacter: "•"
                                        readOnly: root.busy
                                        clip: true
                                        onAccepted: root.submitUnlock()
                                    }
                                }
                            }
                        }

                        PillButton {
                            label: root.busy ? "…" : "Unlock"
                            hint: "↵"
                            primary: true
                            implicitHeight: 58
                            onClicked: root.submitUnlock()
                        }
                    }
                }

                // ══════════════════════════════════════════════════════════════
                // VIEW 4: FIRST-TIME SETUP VIEW
                // ══════════════════════════════════════════════════════════════
                ColumnLayout {
                    visible: root.view === "unregistered"
                    Layout.fillWidth: true
                    spacing: 18

                    Column {
                        Layout.alignment: Qt.AlignHCenter
                        Layout.topMargin: 10
                        spacing: 8

                        Rectangle {
                            anchors.horizontalCenter: parent.horizontalCenter
                            width: 64
                            height: 64
                            radius: 32
                            color: root.c.primaryContainer
                            Text {
                                anchors.centerIn: parent
                                text: "󰌋"
                                font.family: root.monoFont
                                font.pixelSize: 28
                                color: root.c.onPrimaryContainer
                            }
                        }

                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            text: "One-time Bitwarden login required"
                            font.family: root.uiFont
                            font.pixelSize: 20
                            font.weight: Font.Medium
                            color: root.c.onSurface
                        }

                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            text: "Register this device with your Bitwarden API key & master password once."
                            font.family: root.uiFont
                            font.pixelSize: 14
                            color: root.c.onSurfaceVariant
                        }
                    }

                    RowLayout {
                        Layout.alignment: Qt.AlignHCenter
                        Layout.bottomMargin: 8
                        spacing: 12
                        PillButton {
                            icon: "󰌾"
                            label: "Open Setup Terminal"
                            primary: true
                            onClicked: {
                                root.closeOverlay();
                                root.runDetachedApi(["setup"], null);
                            }
                        }
                        PillButton {
                            icon: "󰢁"
                            label: "Generate Password Offline"
                            onClicked: {
                                root.view = "generate";
                                root.runApi("generate", [root.genStyle], null);
                            }
                        }
                    }
                }

                // ══════════════════════════════════════════════════════════════
                // VIEW 5: ADD NEW LOGIN FORM
                // ══════════════════════════════════════════════════════════════
                ColumnLayout {
                    visible: root.view === "add"
                    Layout.fillWidth: true
                    spacing: 12

                    Rectangle {
                        visible: root.lastSaved !== null && !root.busy && !root.statusIsError
                        Layout.fillWidth: true
                        implicitHeight: 62
                        radius: 18
                        color: root.c.successContainer
                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 16
                            anchors.rightMargin: 12
                            spacing: 10
                            Text {
                                text: "Saved " + (root.lastSaved ? root.lastSaved.name : "")
                                font.family: root.uiFont
                                font.pixelSize: 15
                                font.weight: Font.Medium
                                color: root.c.onSuccessContainer
                                Layout.fillWidth: true
                            }
                            PillButton {
                                icon: "󰌌"
                                label: "Type"
                                compact: true
                                primary: true
                                onClicked: {
                                    const pw = root.lastSaved ? root.lastSaved.password : "";
                                    root.closeOverlay();
                                    root.runDetachedApi(["type-literal"], {text: pw});
                                }
                            }
                            PillButton {
                                icon: "󰆏"
                                label: "Copy"
                                compact: true
                                onClicked: {
                                    const pw = root.lastSaved ? root.lastSaved.password : "";
                                    root.closeOverlay();
                                    root.runDetachedApi(["copy-literal"], {text: pw, clear_after: 45});
                                }
                            }
                            PillButton {
                                label: "Vault"
                                compact: true
                                onClicked: {
                                    root.lastSaved = null;
                                    root.view = "search";
                                }
                            }
                        }
                    }

                    FormField {
                        id: addName
                        leadingIcon: "󰀄"
                        placeholder: "Entry name (e.g. GitHub, OpenRouter) *"
                        nextField: addUser
                        onAccepted: addUser.forceActiveFocus()
                    }

                    FormField {
                        id: addUser
                        leadingIcon: "󰇮"
                        placeholder: "Username or email (optional)"
                        prevField: addName
                        nextField: addPass
                        onAccepted: addPass.forceActiveFocus()
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        FormField {
                            id: addPass
                            leadingIcon: "󰌾"
                            placeholder: "Password *"
                            isPassword: true
                            reveal: root.addReveal
                            prevField: addUser
                            nextField: addUri
                            onAccepted: addUri.forceActiveFocus()
                        }
                        PillButton {
                            icon: root.addReveal ? "󰈉" : "󰈈"
                            hint: "Alt+R"
                            implicitHeight: 52
                            onClicked: root.addReveal = !root.addReveal
                        }
                        PillButton {
                            icon: "󰢁"
                            label: "Generate"
                            hint: "Alt+G"
                            implicitHeight: 52
                            onClicked: root.runApi("generate", ["strong24"], null)
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        FormField {
                            id: addUri
                            leadingIcon: "󰖟"
                            placeholder: "https://example.com (optional)"
                            prevField: addPass
                            nextField: addFolder
                            onAccepted: addFolder.forceActiveFocus()
                        }
                        FormField {
                            id: addFolder
                            leadingIcon: "󰉋"
                            placeholder: "Folder (optional)"
                            Layout.preferredWidth: 240
                            Layout.fillWidth: false
                            prevField: addUri
                            nextField: addNotes
                            onAccepted: addNotes.forceActiveFocus()
                        }
                    }

                    Flow {
                        visible: root.folders.length > 0
                        Layout.fillWidth: true
                        spacing: 8
                        Repeater {
                            model: root.folders.slice(0, 8)
                            delegate: PillButton {
                                required property string modelData
                                label: modelData
                                compact: true
                                primary: addFolder.text === modelData
                                onClicked: addFolder.text = (addFolder.text === modelData ? "" : modelData)
                            }
                        }
                    }

                    FormField {
                        id: addNotes
                        leadingIcon: "󰎞"
                        placeholder: "Notes (optional)"
                        prevField: addFolder
                        onAccepted: root.submitAddEntry()
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        Item { Layout.fillWidth: true }
                        PillButton {
                            label: "Cancel"
                            hint: "Esc"
                            onClicked: root.goBack()
                        }
                        PillButton {
                            icon: "󰄬"
                            label: root.busy ? "Saving…" : "Save to Bitwarden"
                            hint: "Ctrl+↵"
                            primary: true
                            onClicked: root.submitAddEntry()
                        }
                    }
                }

                // ══════════════════════════════════════════════════════════════
                // VIEW 6: PASSWORD GENERATOR VIEW
                // ══════════════════════════════════════════════════════════════
                ColumnLayout {
                    visible: root.view === "generate"
                    Layout.fillWidth: true
                    spacing: 14

                    Flow {
                        Layout.fillWidth: true
                        spacing: 8
                        Repeater {
                            model: root.genStyles
                            delegate: PillButton {
                                required property var modelData
                                label: modelData.label
                                hint: modelData.key
                                compact: true
                                primary: root.genStyle === modelData.id
                                onClicked: {
                                    root.genStyle = modelData.id;
                                    root.runApi("generate", [modelData.id], null);
                                }
                            }
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 62
                        radius: 18
                        color: root.c.surfaceContainer
                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 20
                            anchors.rightMargin: 12
                            spacing: 10

                            Text {
                                Layout.fillWidth: true
                                text: root.genPassword
                                    ? (root.genReveal ? root.genPassword : "•".repeat(Math.min(root.genPassword.length, 32)))
                                    : "Generating…"
                                font.family: root.monoFont
                                font.pixelSize: 17
                                color: root.c.onSurface
                                elide: Text.ElideMiddle
                            }

                            PillButton {
                                icon: root.genReveal ? "󰈉" : "󰈈"
                                hint: "V"
                                compact: true
                                onClicked: root.genReveal = !root.genReveal
                            }

                            PillButton {
                                icon: "󰑓"
                                hint: "R"
                                compact: true
                                onClicked: root.runApi("generate", [root.genStyle], null)
                            }
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        PillButton {
                            icon: "󰆏"
                            label: "Copy (45s)"
                            hint: "C"
                            primary: true
                            onClicked: {
                                const pw = root.genPassword;
                                if (!pw) return;
                                root.closeOverlay();
                                root.runDetachedApi(["copy-literal"], {text: pw, clear_after: 45});
                            }
                        }
                        PillButton {
                            icon: "󰌌"
                            label: "Type now"
                            hint: "T"
                            onClicked: {
                                const pw = root.genPassword;
                                if (!pw) return;
                                root.closeOverlay();
                                root.runDetachedApi(["type-literal"], {text: pw});
                            }
                        }
                        PillButton {
                            visible: root.entries.length > 0
                            icon: "＋"
                            label: "Save as Login"
                            hint: "S"
                            onClicked: {
                                const pw = root.genPassword;
                                root.clearAddForm();
                                addPass.text = pw;
                                root.view = "add";
                            }
                        }
                    }
                }

                // ══════════════════════════════════════════════════════════════
                // VIEW 7: EDIT ENTRY VIEW
                // ══════════════════════════════════════════════════════════════
                ColumnLayout {
                    visible: root.view === "edit"
                    Layout.fillWidth: true
                    spacing: 14

                    Text {
                        text: "Replace password inline (notes are preserved), or edit all fields in terminal."
                        font.family: root.uiFont
                        font.pixelSize: 14
                        color: root.c.onSurfaceVariant
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        FormField {
                            id: editPass
                            leadingIcon: "󰌾"
                            placeholder: "New password…"
                            isPassword: true
                            reveal: root.editReveal
                            onAccepted: root.submitEditPassword()
                        }
                        PillButton {
                            icon: root.editReveal ? "󰈉" : "󰈈"
                            hint: "Alt+R"
                            implicitHeight: 52
                            onClicked: root.editReveal = !root.editReveal
                        }
                        PillButton {
                            icon: "󰢁"
                            label: "Generate"
                            hint: "Alt+G"
                            implicitHeight: 52
                            onClicked: root.runApi("generate", ["strong24"], null)
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        PillButton {
                            icon: "󰏫"
                            label: "Open in Terminal ($EDITOR)"
                            hint: "Alt+T"
                            onClicked: {
                                if (!root.selectedEntry) return;
                                const eid = root.selectedEntry.id;
                                root.closeOverlay();
                                root.runDetachedApi(["edit-terminal", eid], null);
                            }
                        }
                        Item { Layout.fillWidth: true }
                        PillButton {
                            icon: "󰄬"
                            label: root.busy ? "Saving…" : "Save Password"
                            hint: "Ctrl+↵"
                            primary: true
                            onClicked: root.submitEditPassword()
                        }
                    }
                }
            }
        }
    }
}
