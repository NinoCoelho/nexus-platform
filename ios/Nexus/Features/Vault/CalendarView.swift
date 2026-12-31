// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

extension Theme {
    /// Theme token name coming from the engine (never hex) → dynamic color.
    static func token(_ name: String?) -> Color {
        switch name {
        case "attention": return attention
        case "danger": return danger
        case "success": return zoneOk
        case "warning": return zoneWarn
        case "text-muted": return subtleText
        default: return accent
        }
    }
}

/// Calendar: monthly grid with dots per day + agenda of the selected day.
/// Shows the events of all vault calendars (or only the one at `onlyPath`).
struct CalendarView: View {
    var onlyPath: String? = nil
    @Environment(ServerStore.self) private var servers
    @State private var month = Calendar.current.startOfMonth(for: Date())
    @State private var selected = Calendar.current.startOfDay(for: Date())
    @State private var events: [CalendarEvent] = []
    @State private var calendars: [CalendarSummary] = []
    @State private var error: String?
    @State private var editing: EventDraft?

    private var cal: Calendar { .current }

    var body: some View {
        ScrollView {
            VStack(spacing: 14) {
                header
                weekdayHeader
                grid
                Divider()
                agenda
            }
            .padding(16)
        }
        .background(Theme.background)
        .navigationTitle(onlyPath.flatMap { p in calendars.first { $0.path == p }?.title } ?? L10n.tr("Calendário"))
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Button { editing = .new(day: selected, calendar: onlyPath ?? calendars.first?.path) } label: { Image(systemName: "plus") }
                    .disabled(calendars.isEmpty)
            }
        }
        .task(id: month) { await load() }
        .refreshable { await load() }
        .sheet(item: $editing) { draft in
            EventSheet(draft: draft, calendars: calendars) { await load() }
        }
    }

    // MARK: Header / grid

    private var header: some View {
        HStack {
            Text(month.formatted(.dateTime.month(.wide).year())).font(Theme.display(26))
            Spacer()
            Button { shift(-1) } label: { Image(systemName: "chevron.left") }
            Button("Hoje") { month = cal.startOfMonth(for: Date()); selected = cal.startOfDay(for: Date()) }.font(.footnote)
            Button { shift(1) } label: { Image(systemName: "chevron.right") }
        }
    }

    private func shift(_ n: Int) {
        month = cal.date(byAdding: .month, value: n, to: month) ?? month
    }

    private var weekdayHeader: some View {
        HStack {
            ForEach(Array(cal.veryShortStandaloneWeekdaySymbols.rotated(by: cal.firstWeekday - 1).enumerated()), id: \.offset) { _, s in
                Text(s).font(.caption2.weight(.semibold)).foregroundStyle(Theme.subtleText).frame(maxWidth: .infinity)
            }
        }
    }

    private var days: [Date] {
        let first = month
        let lead = (cal.component(.weekday, from: first) - cal.firstWeekday + 7) % 7
        let start = cal.date(byAdding: .day, value: -lead, to: first)!
        return (0..<42).compactMap { cal.date(byAdding: .day, value: $0, to: start) }
    }

    private var grid: some View {
        let cols = Array(repeating: GridItem(.flexible(), spacing: 2), count: 7)
        return LazyVGrid(columns: cols, spacing: 2) {
            ForEach(days, id: \.self) { day in
                let inMonth = cal.isDate(day, equalTo: month, toGranularity: .month)
                let isSel = cal.isDate(day, inSameDayAs: selected)
                let dayEvents = events(on: day)
                Button { selected = day } label: {
                    VStack(spacing: 3) {
                        Text("\(cal.component(.day, from: day))")
                            .font(.callout.weight(cal.isDateInToday(day) ? .bold : .regular))
                            .foregroundStyle(isSel ? Theme.onPrimary : (inMonth ? Theme.ink : Theme.subtleText.opacity(0.5)))
                            .frame(width: 30, height: 30)
                            .background(Circle().fill(isSel ? Theme.accent : (cal.isDateInToday(day) ? Theme.selected : .clear)))
                        HStack(spacing: 2) {
                            ForEach(Array(dayEvents.prefix(3).enumerated()), id: \.offset) { _, e in
                                Circle().fill(color(for: e)).frame(width: 5, height: 5)
                            }
                        }.frame(height: 6)
                    }
                    .frame(maxWidth: .infinity, minHeight: 46)
                }
                .buttonStyle(.plain)
            }
        }
    }

    // MARK: Agenda

    private var agenda: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(selected.formatted(.dateTime.weekday(.wide).day().month(.wide))).font(.headline)
            if let error { ErrorBanner(message: error) }
            let list = events(on: selected)
            if list.isEmpty {
                Text("Nada agendado").font(.subheadline).foregroundStyle(Theme.subtleText).padding(.vertical, 12)
            }
            ForEach(list, id: \.occurrenceKey) { e in
                Button { editing = .edit(e) } label: { EventRow(event: e, color: color(for: e), cal: cal) }
                    .buttonStyle(.plain)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    // MARK: Data

    private func start(of e: CalendarEvent) -> Date? { DateParsing.date(e.occurrence_start ?? e.start) }

    private func events(on day: Date) -> [CalendarEvent] {
        events.filter { e in start(of: e).map { cal.isDate($0, inSameDayAs: day) } ?? false }
            .sorted { (start(of: $0) ?? .distantPast) < (start(of: $1) ?? .distantPast) }
    }

    private func color(for e: CalendarEvent) -> Color {
        Theme.token(calendars.first { $0.path == e.path }?.color)
    }

    private func load() async {
        guard let client = servers.client else { return }
        let from = cal.date(byAdding: .day, value: -7, to: month)!
        let to = cal.date(byAdding: .day, value: 49, to: month)!
        do {
            if calendars.isEmpty { calendars = try await client.calendars() }
            let all = try await client.calendarEvents(from: DateParsing.isoString(from), to: DateParsing.isoString(to))
            events = onlyPath.map { p in all.filter { $0.path == p } } ?? all
            error = nil
        } catch { self.error = error.localizedDescription }
    }
}

private struct EventRow: View {
    let event: CalendarEvent
    let color: Color
    let cal: Calendar

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            RoundedRectangle(cornerRadius: 2).fill(color).frame(width: 4)
            VStack(alignment: .leading, spacing: 2) {
                Text(event.title).font(Theme.reading(16)).foregroundStyle(Theme.ink)
                    .strikethrough(event.status == "done")
                Text(timeText).font(.caption).foregroundStyle(Theme.subtleText)
                if let t = event.calendar_title { Text(t).font(.caption2).foregroundStyle(Theme.subtleText) }
            }
            Spacer()
            if event.rrule?.isEmpty == false { Image(systemName: "repeat").font(.caption).foregroundStyle(Theme.subtleText) }
            if event.status == "done" { Image(systemName: "checkmark.circle.fill").foregroundStyle(Theme.zoneOk) }
        }
        .padding(10)
        .background(RoundedRectangle(cornerRadius: 10).fill(Theme.panel))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(Theme.border))
        .contentShape(Rectangle())
    }

    private var timeText: String {
        if event.all_day == true || event.start.count <= 10 { return L10n.tr("Dia inteiro") }
        guard let s = DateParsing.date(event.occurrence_start ?? event.start) else { return "" }
        var t = s.formatted(date: .omitted, time: .shortened)
        if let e = event.end.flatMap(DateParsing.date) { t += " – " + e.formatted(date: .omitted, time: .shortened) }
        return t
    }
}

// MARK: - Edit sheet

enum EventDraft: Identifiable {
    case new(day: Date, calendar: String?)
    case edit(CalendarEvent)
    var id: String {
        switch self { case .new: return "new"; case .edit(let e): return e.occurrenceKey }
    }
}

private struct EventSheet: View {
    let draft: EventDraft
    let calendars: [CalendarSummary]
    let onSaved: () async -> Void
    @Environment(ServerStore.self) private var servers
    @Environment(\.dismiss) private var dismiss
    @State private var title = ""
    @State private var notes = ""
    @State private var allDay = false
    @State private var start = Date()
    @State private var end = Date().addingTimeInterval(3600)
    @State private var calendarPath = ""
    @State private var remind = 0
    @State private var error: String?
    @State private var existing: CalendarEvent?
    @State private var confirmDelete = false

    var body: some View {
        NavigationStack {
            Form {
                if let error { Section { ErrorBanner(message: error) } }
                Section {
                    TextField("Título", text: $title)
                    if existing == nil && calendars.count > 1 {
                        Picker("Calendário", selection: $calendarPath) {
                            ForEach(calendars) { Text($0.title).tag($0.path) }
                        }
                    }
                }
                Section {
                    Toggle("Dia inteiro", isOn: $allDay)
                    DatePicker("Início", selection: $start, displayedComponents: allDay ? .date : [.date, .hourAndMinute])
                    if !allDay { DatePicker("Fim", selection: $end, in: start..., displayedComponents: [.date, .hourAndMinute]) }
                    Picker("Lembrete", selection: $remind) {
                        Text("Nenhum").tag(0); Text("5 min").tag(5); Text("15 min").tag(15)
                        Text("1 h").tag(60); Text("1 dia").tag(1440)
                    }
                    if existing?.rrule?.isEmpty == false {
                        Label("Evento recorrente — editado na web", systemImage: "repeat").font(.footnote).foregroundStyle(Theme.subtleText)
                    }
                }
                Section("Notas") { TextField("Notas", text: $notes, axis: .vertical).lineLimit(2...8) }
                if let e = existing {
                    Section {
                        Button(e.status == "done" ? "Reabrir" : "Marcar como concluído") { Task { await toggleDone(e) } }
                        Button("Excluir evento", role: .destructive) { confirmDelete = true }
                    }
                }
            }
            .navigationTitle(existing == nil ? "Novo evento" : "Evento")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancelar") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Salvar") { Task { await save() } }.disabled(title.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
            .confirmationDialog("Excluir este evento?", isPresented: $confirmDelete, titleVisibility: .visible, presenting: existing) { e in
                Button("Excluir", role: .destructive) { Task { await remove(e) } }
            } message: { e in
                let name = e.title.isEmpty ? L10n.tr("Sem título") : e.title
                if e.rrule?.isEmpty == false {
                    Text("Todas as repetições de “\(name)” serão excluídas. Não é possível desfazer.")
                } else {
                    Text("“\(name)” será excluído. Não é possível desfazer.")
                }
            }
            .onAppear(perform: setup)
        }
        .presentationDetents([.large])
    }

    private func setup() {
        switch draft {
        case .new(let day, let cal):
            calendarPath = cal ?? calendars.first?.path ?? ""
            start = Calendar.current.date(bySettingHour: 9, minute: 0, second: 0, of: day) ?? day
            end = start.addingTimeInterval(3600)
        case .edit(let e):
            existing = e; calendarPath = e.path ?? ""
            title = e.title; notes = e.body ?? ""
            allDay = e.all_day == true || e.start.count <= 10
            start = DateParsing.date(e.occurrence_start ?? e.start) ?? Date()
            end = e.end.flatMap(DateParsing.date) ?? start.addingTimeInterval(3600)
            remind = e.remind_before_min ?? 0
        }
    }

    private func payload() -> [String: AnyJSON] {
        var b: [String: AnyJSON] = ["title": .string(title), "body": .string(notes), "all_day": .bool(allDay)]
        if allDay {
            b["start"] = .string(DateParsing.dayString(start))
        } else {
            b["start"] = .string(DateParsing.isoString(start))
            b["end"] = .string(DateParsing.isoString(max(end, start)))
        }
        b["remind_before_min"] = remind == 0 ? .null : .number(Double(remind))
        return b
    }

    private func save() async {
        guard let client = servers.client else { return }
        do {
            if let e = existing {
                // Recurring: changing start/end would rewrite the series — only title/notes/reminder.
                var p = payload()
                if e.rrule?.isEmpty == false { p["start"] = nil; p["end"] = nil; p["all_day"] = nil }
                try await client.calendarPatchEvent(path: e.path ?? calendarPath, id: e.id, patch: p)
            } else {
                try await client.calendarAddEvent(path: calendarPath, body: payload())
            }
            await onSaved(); dismiss()
        } catch { self.error = error.localizedDescription }
    }

    private func toggleDone(_ e: CalendarEvent) async {
        guard let client = servers.client else { return }
        var p: [String: AnyJSON]
        if e.rrule?.isEmpty == false {
            let occ = e.occurrence_start ?? e.start
            p = [e.status == "done" ? "uncomplete_occurrence" : "complete_occurrence": .string(occ)]
        } else {
            p = ["status": .string(e.status == "done" ? "scheduled" : "done")]
        }
        do { try await client.calendarPatchEvent(path: e.path ?? calendarPath, id: e.id, patch: p); await onSaved(); dismiss() }
        catch { self.error = error.localizedDescription }
    }

    private func remove(_ e: CalendarEvent) async {
        guard let client = servers.client else { return }
        do { try await client.calendarDeleteEvent(path: e.path ?? calendarPath, id: e.id); await onSaved(); dismiss() }
        catch { self.error = error.localizedDescription }
    }
}

private extension Calendar {
    func startOfMonth(for d: Date) -> Date { self.date(from: dateComponents([.year, .month], from: d)) ?? d }
}

private extension Array {
    func rotated(by n: Int) -> [Element] {
        guard !isEmpty else { return self }
        let k = ((n % count) + count) % count
        return Array(self[k...] + self[..<k])
    }
}
