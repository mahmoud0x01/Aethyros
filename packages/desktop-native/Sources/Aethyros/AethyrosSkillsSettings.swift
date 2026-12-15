import SwiftUI

struct AethyrosSkillsSettings: View {
    let store: SessionStore

    private struct TaskType: Decodable, Identifiable { let id: String; let label: String }
    private struct Skill: Decodable, Identifiable {
        let name: String
        let description: String
        let disabledFor: [String]
        var id: String { name }
    }
    private struct Catalog: Decodable { let taskTypes: [TaskType]; let skills: [Skill] }

    @State private var catalog: Catalog?
    @State private var taskType = "coding"
    @State private var filter = ""
    @State private var status: String?
    @State private var busy = false

    var body: some View {
        VStack(spacing: 10) {
            HStack {
                Picker("Task type", selection: $taskType) {
                    ForEach(catalog?.taskTypes ?? []) { type in Text(type.label).tag(type.id) }
                }.fixedSize()
                TextField("Find a skill", text: $filter).textFieldStyle(.roundedBorder)
                Button("Import Local Skills") { Task { await load(importing: true) } }.disabled(busy)
            }.padding(.horizontal, 22).padding(.top, 12)
            if let status { Text(status).font(.footnote).foregroundStyle(.secondary).frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal, 22) }
            if busy && catalog == nil { ProgressView().frame(maxHeight: .infinity) }
            else if let catalog, !catalog.skills.isEmpty {
                List(catalog.skills.filter { filter.isEmpty || ($0.name + " " + $0.description).localizedCaseInsensitiveContains(filter) }) { skill in
                    Toggle(isOn: Binding(get: { !skill.disabledFor.contains(taskType) },
                                         set: { enabled in Task { await change(skill, category: taskType, enabled: enabled) } })) {
                        VStack(alignment: .leading, spacing: 3) {
                            Text(skill.name).fontWeight(.medium)
                            Text(skill.description).font(.footnote).foregroundStyle(.secondary).lineLimit(2)
                        }.padding(.vertical, 3)
                    }.toggleStyle(.switch).disabled(busy)
                }.listStyle(.inset)
            } else {
                ContentUnavailableView("No skills imported", systemImage: "books.vertical",
                                       description: Text("Import the skills already installed on this machine."))
                    .frame(maxHeight: .infinity)
            }
        }
        .task { await load() }
    }

    private func load(importing: Bool = false) async {
        busy = true
        defer { busy = false }
        do {
            if importing {
                let reply = try await AethyrosModel.request(store, "v1/skills/import", method: "POST")
                let result = try JSONDecoder().decode([String: Int].self, from: reply)
                status = "Imported \(result["imported"] ?? 0) skills."
            }
            let decoder = JSONDecoder()
            decoder.keyDecodingStrategy = .convertFromSnakeCase
            catalog = try decoder.decode(Catalog.self, from: await AethyrosModel.request(store, "v1/skills"))
        } catch { status = error.localizedDescription }
    }

    private func change(_ skill: Skill, category: String, enabled: Bool) async {
        busy = true
        defer { busy = false }
        do {
            let body = try JSONSerialization.data(withJSONObject: ["name": skill.name, "task_type": category, "enabled": enabled])
            _ = try await AethyrosModel.request(store, "v1/skills/settings", method: "PUT", body: body)
            await load()
        } catch { status = error.localizedDescription }
    }
}
