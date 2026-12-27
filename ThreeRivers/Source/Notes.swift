import AppKit
import SwiftUI

enum Seat: Int, CaseIterable {
    case left, opposite, right
    var title: String { ["上家","对家","下家"][rawValue] }
    var key: String { ["left","opposite","right"][rawValue] }
    var shortcut: String { "⌘" + String(rawValue + 3) }
}

// Keep the native text system separate from the live screen-update cycle.
@MainActor final class RiverNotes: NSObject, ObservableObject, NSTextViewDelegate, @MainActor NSTextStorageDelegate {
    let group:PanelGroup
    let seat:Seat
    var label:String {seat.title + group.title + "识别结果"}
    var identifier:String {group.identifier + "." + seat.key}
    init(group:PanelGroup, seat:Seat){
        self.group=group
        self.seat=seat
        super.init()
    }
    func attach(_ input:NSTextView){
        history.removeAllActions()
        editor=input
    }
    static var attributes: [NSAttributedString.Key:Any] {
        [.font:NSFont.monospacedSystemFont(ofSize:14,weight:.regular),
         .foregroundColor:NSColor(white:0.94,alpha:1)]
    }
    var changed:((String)->Void)?
    @Published private(set) var text = "" {
        didSet { if oldValue != text {changed?(text)} }
    }
    @Published private(set) var focused = false
    weak var editor: NSTextView?
    var scrollView:NSScrollView?
    private let history:UndoManager = {
        let undo=UndoManager()
        undo.levelsOfUndo=50
        return undo
    }()
    func undoManager(for view:NSTextView) -> UndoManager? {history}

    func textStorage(_ storage:NSTextStorage, didProcessEditing mask:NSTextStorageEditActions,
                     range:NSRange, changeInLength:Int) {
        // Undo, paste and accessibility edits can update storage without a typing event.
        if mask.contains(.editedCharacters) && text != storage.string {text=storage.string}
    }
    func textDidBeginEditing(_ notification: Notification) { focused = true }
    func textDidEndEditing(_ notification: Notification) { focused = false }

    private(set) var pendingSelection=false
    func cancelSelection(){pendingSelection=false}
    @objc func selectResults() {
        pendingSelection=true
        guard let editor,let window=editor.window,window.makeFirstResponder(editor) else {return}
        pendingSelection=false
        editor.selectAll(nil)
        editor.scrollRangeToVisible(NSRange(location: 0, length: 0))
    }

    func replace(with newText: String) {
        guard newText != text else { return }
        guard let editor else { text = newText; return }
        editor.breakUndoCoalescing()
        let range = NSRange(location: 0, length: editor.string.utf16.count)
        guard editor.shouldChangeText(in:range,replacementString:newText) else {return}
        editor.textStorage?.replaceCharacters(in:range,with:NSAttributedString(string:newText,attributes:Self.attributes))
        editor.didChangeText()
        editor.breakUndoCoalescing()
        editor.setSelectedRange(NSRange(location: editor.string.utf16.count, length: 0))
        editor.typingAttributes = Self.attributes
        editor.scrollRangeToVisible(NSRange(location: 0, length: 0))
    }
    func clear() {
        guard let editor else {return}
        editor.window?.makeFirstResponder(editor)
        replace(with: "")
    }
    func resetRound() {
        setSnapshot("")
    }
    func setSnapshot(_ value:String) {
        pendingSelection=false
        let editable=editor?.isEditable
        if editable==false {editor?.isEditable=true}
        replace(with:value)
        if editable==false {editor?.isEditable=false}
        history.removeAllActions()
    }
    func copyAll() {
        guard !text.isEmpty else {return}
        let pb = NSPasteboard.general
        pb.clearContents()
        pb.setString(text, forType: .string)
    }

}

// Resolve every label before changing any field. An absent seat is left untouched.
enum ResultImport {
    static func parse(_ contents: String) throws -> [Seat:String] {
        var text=contents
        if text.first == "\u{feff}" {text.removeFirst()}
        let lines=text.split(whereSeparator: { $0.isNewline }).map {
            String($0).trimmingCharacters(in:.whitespacesAndNewlines)
        }.filter{!$0.isEmpty}
        guard (1...3).contains(lines.count), !text.contains("\0") else {throw CocoaError(.fileReadCorruptFile)}
        let delimiters=CharacterSet.whitespaces.union(CharacterSet(charactersIn:"：:="))
        var updates=[Seat:String]()
        var unlabelled=[String]()
        for line in lines {
            let label=String(line.unicodeScalars.prefix(while:{ !delimiters.contains($0) }))
            let value=String(line.dropFirst(label.count)).trimmingCharacters(in:delimiters)
            let key=label.lowercased()
            if let seat=Seat.allCases.first(where:{ $0.title==label || $0.key==key || ($0 == .opposite && key=="across") }) {
                guard !value.isEmpty,updates[seat]==nil else {throw CocoaError(.fileReadCorruptFile)}
                updates[seat]=value
            } else {
                unlabelled.append(line)
            }
        }
        if unlabelled.isEmpty {return updates}
        guard unlabelled.count==3,updates.isEmpty else {throw CocoaError(.fileReadCorruptFile)}
        return Dictionary(uniqueKeysWithValues:zip(Seat.allCases,unlabelled))
    }
    static func load(_ url:URL) throws -> [Seat:String] {
        guard url.isFileURL,url.pathExtension.lowercased()=="txt" else {throw CocoaError(.fileReadUnknown)}
        let attrs=try url.resourceValues(forKeys:[.isRegularFileKey,.fileSizeKey])
        guard attrs.isRegularFile==true, let size=attrs.fileSize,(1...65536).contains(size) else {throw CocoaError(.fileReadUnknown)}
        let file=try FileHandle(forReadingFrom:url)
        defer {try? file.close()}
        guard let data=try file.read(upToCount:65537),data.count<=65536,
              let value=String(data:data,encoding:.utf8) else {throw CocoaError(.fileReadCorruptFile)}
        return try parse(value)
    }
}

private final class InputView: NSTextView {
    weak var owner: RiverNotes?
    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        if window != nil && owner?.pendingSelection==true {
            DispatchQueue.main.async { [weak self] in
                guard let self, self.window != nil, let owner=self.owner, owner.pendingSelection else {return}
                owner.selectResults()
            }
        }
    }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool {true}
    override var mouseDownCanMoveWindow: Bool {false}
}

private struct NativeInput: NSViewRepresentable {
    var notes: RiverNotes
    let locked:Bool

    func makeNSView(context: Context) -> NSScrollView {
        if let scroll=notes.scrollView {return scroll}
        let scroll = NSScrollView()
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        scroll.drawsBackground = false
        scroll.borderType = .noBorder
        let input = InputView(frame: NSRect(x:0,y:0,width:260,height:76))
        input.owner=notes
        input.minSize = .zero
        input.maxSize = NSSize(width:CGFloat.greatestFiniteMagnitude, height:CGFloat.greatestFiniteMagnitude)
        input.isVerticallyResizable = true
        input.isHorizontallyResizable = false
        input.autoresizingMask = [.width]
        input.textContainer?.containerSize = NSSize(width:260,height:CGFloat.greatestFiniteMagnitude)
        input.textContainer?.widthTracksTextView = true
        input.textContainerInset = NSSize(width:5,height:7)
        input.isEditable = true
        input.isSelectable = true
        input.allowsUndo = true
        input.isRichText = false
        input.importsGraphics = false
        input.drawsBackground = false
        input.usesFindBar = false
        input.isAutomaticSpellingCorrectionEnabled = false
        input.isContinuousSpellCheckingEnabled = false
        input.isAutomaticQuoteSubstitutionEnabled = false
        input.isAutomaticDashSubstitutionEnabled = false
        input.isAutomaticTextReplacementEnabled = false
        input.isAutomaticLinkDetectionEnabled = false
        input.font = .monospacedSystemFont(ofSize:14,weight:.regular)
        input.textColor = NSColor(white:0.94,alpha:1)
        input.insertionPointColor = .systemMint
        input.setAccessibilityLabel(notes.label)
        input.setAccessibilityIdentifier(notes.identifier)
        input.setAccessibilityHelp("仅填写"+notes.seat.title+notes.group.title+"，回车换行。按 "+notes.seat.shortcut+" 全选本框。")
        input.textStorage?.setAttributedString(NSAttributedString(string:notes.text,attributes:RiverNotes.attributes))
        input.typingAttributes = RiverNotes.attributes
        input.delegate = notes
        input.textStorage?.delegate = notes
        notes.attach(input)
        scroll.documentView = input
        notes.scrollView=scroll
        return scroll
    }
    func updateNSView(_ scroll: NSScrollView,context:Context) {
        // NSTextView owns the selection, undo history and IME marked range.
        if notes.editor?.isEditable==locked {notes.editor?.isEditable = !locked}
    }
}

struct ResultsPanel: View {
    @ObservedObject var notes: RiverNotes
    @ObservedObject var table:LocalTable
    let tint:Color
    let compact: Bool
    var body: some View {
        VStack(spacing:5) {
            HStack(spacing:8) {
                Button {notes.selectResults()} label: {
                    HStack(spacing:5) {
                        Text(notes.seat.title+(table.active && !table.automatic ? "新增" : "")+notes.group.title)
                            .fontWeight(.medium).foregroundStyle(tint)
                        Text(notes.seat.shortcut).foregroundStyle(.secondary)
                    }
                }.help("聚焦并全选"+notes.label)
                Spacer(minLength:1)
                Button("复制"){notes.copyAll()}.disabled(notes.text.isEmpty)
                    .accessibilityLabel("复制"+notes.seat.title+notes.group.title)
                Button("清空"){notes.clear()}.disabled(notes.text.isEmpty || table.automatic || table.busy)
                    .accessibilityLabel("清空"+notes.seat.title+notes.group.title)
                    .help("只清空这一家，按 ⌘Z 撤销")
            }
            .buttonStyle(.borderless).font(.system(size:12)).padding(.horizontal,3)
            ZStack(alignment:.topLeading) {
                RoundedRectangle(cornerRadius:8).fill(Color.black.opacity(0.22))
                NativeInput(notes:notes,locked:table.automatic || table.busy).padding(1)
                if notes.text.isEmpty && !notes.focused {
                    Text(table.automatic ? "等待识别" : (table.active ? "只填新增" : "输入"+notes.seat.title)+notes.group.title)
                        .font(.system(size:13)).foregroundStyle(Color.white.opacity(0.43))
                        .padding(.leading,11).padding(.top,8)
                        .allowsHitTesting(false).accessibilityHidden(true)
                }
            }
            .frame(height:compact ? 51 : 70)
            .overlay(RoundedRectangle(cornerRadius:8).stroke(notes.focused ? tint : Color.white.opacity(0.16),lineWidth:1).allowsHitTesting(false))
        }
        .padding(.horizontal,7).padding(.bottom,7)
    }
}
