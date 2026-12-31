/-
4.5.0, Lot 8. Tasks and memory blocks: compare-and-set on an append-only history.

Models `work_state.create/update/block_cas/conflict/etag`, `SQLiteBlocks.set` with `cas_enabled` and
`server._h_request_status`, AS THE CODE IS, the reopened task that keeps its resolution included. Texts are codes
(`blank`, `oversized`); titles, owners, evidence entries and reasons are plain codes. Left out: timestamps, `stale`,
duplicate warnings, provenance, project aliases, paging.
-/
import MemoryOS.Requests

namespace MemoryOS

/-- Text codes: 0 is `""`, 1 is whitespace only (`.strip()` is empty), every other code holds a visible character. -/
def blank (t : Nat) : Bool := t ≤ 1
/-- Codes 100-199 are longer than `block_char_limit`; `clip` is the text cut at the limit (`text[:char_limit]`). -/
def oversized (t : Nat) : Bool := 100 ≤ t && t < 200
def clip (t : Nat) : Nat := if oversized t then t + 100 else t

def visible : Option Nat → Bool
  | none => false
  | some t => !blank t

inductive Status where | opened | blocked | done
deriving DecidableEq, Repr

structure Task where
  id : Nat
  project : Nat
  title : Nat
  status : Status
  owner : Option Nat
  nextAction : Nat
  blockedReason : Option Nat
  resolution : Option Nat
  evidence : List Nat
deriving DecidableEq, Repr

structure TaskVersion where
  rev : Nat
  task : Task
deriving DecidableEq, Repr

/-- `target = none` is the global scope. `seq` is the rowid of `block_versions`, shared by ALL blocks. -/
structure BlockVersion where
  seq : Nat
  target : Option Nat
  name : Nat
  text : Nat
  evidence : List Nat
deriving DecidableEq, Repr

/-- `ident` is `store_instance_id`; `epoch` counts the physical purges (0: never purged, 4.5.0 Lot 5). Histories are
append-only between two purges, newest first here. -/
structure Store where
  ident : Nat
  epoch : Nat := 0
  tasks : List TaskVersion
  blocks : List BlockVersion
deriving DecidableEq, Repr

inductive Obj where | task (id : Nat) | block (name : Nat)
deriving DecidableEq, Repr

/-- `w1:<store>:sha256([store, scope, object, revision, epoch?])`, kept as its arguments: two equal digests with other
arguments are an SHA-256 collision, excluded by assumption. The epoch of a purge is written only after one (Lot 5).
`junk`: a string that names no store, or names this one with a wrong digest. `alien i`: a string that begins with `w1:`
and whose second field is not this store's identity (`w1:`, `w1:zzz`, ...): the code decides `identity_changed` from that
field ALONE, the digest is never read. -/
inductive Etag where
  | tag (store epoch scope : Nat) (obj : Obj) (rev : Nat)
  | junk (n : Nat)
  | alien (store : Nat)
deriving DecidableEq, Repr

/-- The scope string of a tag: the global scope is written `"global"`, exactly like a project NAMED `global`, whose
code is 0. See `block_tag_identifies_version`: this collision is harmless. -/
def scopeCode : Option Nat → Nat
  | none => 0
  | some p => p

/-- `none`: field absent from the patch; `some none`: explicit null (refused upstream for the required fields). -/
structure Patch where
  title : Option Nat := none
  status : Option Status := none
  owner : Option (Option Nat) := none
  nextAction : Option Nat := none
  blockedReason : Option (Option Nat) := none
  resolution : Option (Option Nat) := none
  reopen : Bool := false
deriving DecidableEq, Repr

inductive Op where
  | create (id project title : Nat) (owner : Option Nat) (nextAction : Nat) (evidence : List Nat)
  | update (id project : Nat) (expected : Etag) (patch : Patch) (evidence : Option (List Nat)) (reason : Nat)
  | blockCas (target : Option Nat) (name : Nat) (expected : Option Etag) (text : Nat)
      (evidence : Option (List Nat)) (reason : Nat)
  /-- The legacy `memory_block_set`, `replace` or `append`. -/
  | blockSet (target : Option Nat) (name text : Nat) (append : Bool)
  /-- A validated call whose handler raises (a malformed task id). -/
  | raising (project n : Nat)
  /-- `MemoryV4.flush`, also run when the engine closes: no effect on tasks and blocks, but one implicit receipt. -/
  | flush
deriving DecidableEq, Repr

inductive Code where
  | revisionConflict | identityChanged | notFound | invalidTransition | reopenRequired | blockTooLarge
deriving DecidableEq, Repr

inductive Res where
  | task (v : TaskVersion) (unchanged : Bool)
  | block (seq : Nat) (unchanged : Bool)
  | legacy (truncated : Bool)
  /-- A refusal is an ordinary result: it completes a receipt. `current`: the tag shown to the caller. -/
  | refused (code : Code) (current : Option Etag)
deriving DecidableEq, Repr

def Res.isRefusal : Res → Bool
  | .refused _ _ => true
  | _ => false

def head (s : Store) (id : Nat) : Option TaskVersion := s.tasks.find? (fun v => v.task.id = id)

def blockHead (s : Store) (target : Option Nat) (name : Nat) : Option BlockVersion :=
  s.blocks.find? (fun v => v.target = target && v.name = name)

def taskTag (s : Store) (v : TaskVersion) : Etag := .tag s.ident s.epoch v.task.project (.task v.task.id) v.rev
def blockTag (s : Store) (v : BlockVersion) : Etag := .tag s.ident s.epoch (scopeCode v.target) (.block v.name) v.seq

/-- `identity_changed`: the tag names another store. -/
def foreign (s : Store) : Etag → Bool
  | .tag i _ _ _ _ => i ≠ s.ident
  | .junk _ => false
  | .alien i => i ≠ s.ident

def nextSeq (s : Store) : Nat :=
  match s.blocks with
  | [] => 1
  | v :: _ => v.seq + 1

/-- The patched task, before the checks: `{**current, **patch}`, new evidence, and an open task has no blocked reason. -/
def merge (t : Task) (p : Patch) (evidence : Option (List Nat)) : Task :=
  let status := p.status.getD t.status
  { t with
    title := p.title.getD t.title
    status := status
    owner := p.owner.getD t.owner
    nextAction := p.nextAction.getD t.nextAction
    blockedReason := if status = .opened then none else p.blockedReason.getD t.blockedReason
    resolution := p.resolution.getD t.resolution
    evidence := evidence.getD t.evidence }

/-- Why a merged task is refused, in the order of `work_state.update`. -/
def transitionError (old : Task) (p : Patch) (new : Task) : Option Code :=
  if old.status = .done ∧ new.status ≠ .done ∧ new.status ≠ .opened then some .invalidTransition
  else if old.status = .done ∧ new.status ≠ .done ∧ p.reopen = false then some .reopenRequired
  else if new.status = .blocked ∧ ¬ (visible new.blockedReason ∧ blank new.nextAction = false) then some .invalidTransition
  else if new.status = .done ∧ ¬ (visible new.resolution ∧ new.evidence ≠ []) then some .invalidTransition
  else none

/-- One operation. `none`: an exception, hence a rollback. -/
def apply (op : Op) (s : Store) : Option (Store × Res) :=
  match op with
  | .raising _ _ => none
  | .flush => some (s, .legacy false)
  | .create id project title owner nextAction evidence =>
    match head s id with
    | some v => some (s, .refused .revisionConflict (if v.task.project = project then some (taskTag s v) else none))
    | none =>
      let v : TaskVersion := { rev := 1, task := { id, project, title, status := .opened, owner, nextAction,
                                                   blockedReason := none, resolution := none, evidence } }
      some ({ s with tasks := v :: s.tasks }, .task v false)
  | .update id project expected patch evidence _ =>
    match head s id with
    | none => some (s, .refused .notFound none)
    | some v =>
      if v.task.project ≠ project then some (s, .refused .notFound none)
      else if foreign s expected then some (s, .refused .identityChanged none)
      else if expected ≠ taskTag s v then some (s, .refused .revisionConflict (some (taskTag s v)))
      else
        let t := merge v.task patch evidence
        match transitionError v.task patch t with
        | some code => some (s, .refused code none)
        | none =>
          if t = v.task then some (s, .task v true)
          else some ({ s with tasks := { rev := v.rev + 1, task := t } :: s.tasks }, .task { rev := v.rev + 1, task := t } false)
  | .blockCas target name expected text evidence _ =>
    let current := blockHead s target name
    if (expected.map (foreign s)).getD false then some (s, .refused .identityChanged none)
    else if expected ≠ current.map (blockTag s) then
      some (s, .refused .revisionConflict (current.map (blockTag s)))
    else if oversized text then some (s, .refused .blockTooLarge none)
    else
      let old := (current.map (·.evidence)).getD []
      let ev := evidence.getD old
      if current.map (fun v => (v.text, v.evidence)) = some (text, ev) then
        some (s, .block ((current.map (·.seq)).getD 0) true)
      else
        let v : BlockVersion := { seq := nextSeq s, target, name, text, evidence := ev }
        some ({ s with blocks := v :: s.blocks }, .block v.seq false)
  | .blockSet target name text _ =>
    match blockHead s target name with
    | some _ => none  -- `cas_required`
    | none =>
      let v : BlockVersion := { seq := nextSeq s, target, name, text := clip text, evidence := [] }
      some ({ s with blocks := v :: s.blocks }, .legacy (oversized text))

/-! ### Requests: canonical content, attested content, status -/

/-- What the caller sent: the operation, the project it named (dropped from the fingerprint of a global block call)
and `variant`, the way defaults were written (omitted, or sent explicitly). -/
structure Request where
  op : Op
  sentProject : Nat
  variant : Nat
deriving DecidableEq, Repr

/-- What the fingerprint sees of a patch: `model_dump` writes an absent field and an explicit null the same way, though
`update` treats them differently (null clears the field, absent keeps it). -/
def Patch.canonical (p : Patch) : Patch :=
  { p with owner := some p.owner.join, blockedReason := some p.blockedReason.join, resolution := some p.resolution.join }

/-- The content the fingerprint hashes: the validated operation, defaults filled in. `raw_args_sha256`, kept in the
receipt for `memory_request_status`, sees the whole `Request`. -/
def canonical (r : Request) : Op :=
  match r.op with
  | .update id project e p ev reason => .update id project e p.canonical ev reason
  | op => op

inductive StatusReply where
  | notFound | conflict | completed (r : Res)
  /-- `unknown`, reason `implicit_receipt_without_result` (4.5.0, Lot 3; a `KeyError` in 4.4.1). -/
  | noResult
  /-- Applied, then physically purged (Lot 5). -/
  | purged
deriving DecidableEq, Repr

abbrev WorkSys := Sys Store Request Res

/-- `memory_request_status`, for the store identity of this store. -/
def requestStatus (s : WorkSys) (k : Key) (r : Request) : StatusReply :=
  match lookup s.receipts k with
  | none => .notFound
  | some c =>
    if c.purged then .purged else if c.request ≠ r then .conflict else if c.explicit then .completed c.result
    else .noResult

def submit (limit : Nat) (s : WorkSys) (k : Key) (explicit : Bool) (r : Request) : WorkSys × Reply Res :=
  exec canonical limit s k explicit r (apply r.op)

/-! ### Refusals and atomicity -/

/-- A refusal, and an `unchanged` answer, leave tasks and blocks exactly as they were. -/
theorem refusal_changes_nothing (op : Op) (s s' : Store) (code : Code) (cur : Option Etag)
    (h : apply op s = some (s', .refused code cur)) : s' = s := by
  unfold apply at h
  split at h
  · simp at h
  · simp at h
  · split at h <;> simp at h; exact h.1.symm
  · split at h
    · simp at h; exact h.1.symm
    · split at h
      · simp at h; exact h.1.symm
      · split at h
        · simp at h; exact h.1.symm
        · split at h
          · simp at h; exact h.1.symm
          · simp only at h
            split at h
            · simp at h; exact h.1.symm
            · split at h <;> simp at h
  · simp only at h
    split at h
    · simp at h; exact h.1.symm
    · split at h
      · simp at h; exact h.1.symm
      · split at h
        · simp at h; exact h.1.symm
        · split at h <;> simp at h
  · split at h <;> simp at h

/-- What an accepted update is: the caller held the tag of the current version, the transition is legal, and the new
state is the old one plus exactly one version, numbered one more, of the merge of the CURRENT task. -/
theorem update_accepted (id project : Nat) (e : Etag) (p : Patch) (ev : Option (List Nat)) (reason : Nat)
    (s s' : Store) (w : TaskVersion) (h : apply (.update id project e p ev reason) s = some (s', .task w false)) :
    ∃ v, head s id = some v ∧ v.task.project = project ∧ e = taskTag s v ∧
      transitionError v.task p (merge v.task p ev) = none ∧ w = { rev := v.rev + 1, task := merge v.task p ev } ∧
      s' = { s with tasks := w :: s.tasks } := by
  simp only [apply] at h
  split at h
  · simp at h
  · rename_i v hv
    split at h
    · simp at h
    · rename_i hp
      split at h
      · simp at h
      · split at h
        · simp at h
        · rename_i he
          split at h
          · simp at h
          · rename_i ht
            split at h
            · simp at h
            · simp at h
              exact ⟨v, hv, by simpa using hp, by simpa using he, ht, h.2.symm, by rw [← h.1, ← h.2]⟩

/-- No lost update (tasks): an accepted update adds one version ON TOP of the history the caller had read (its tag is
the tag of the head), and touches neither the older versions, nor another task, nor a block. -/
theorem no_lost_task_update (id project : Nat) (e : Etag) (p : Patch) (ev : Option (List Nat)) (reason : Nat)
    (s s' : Store) (w : TaskVersion) (h : apply (.update id project e p ev reason) s = some (s', .task w false)) :
    (∃ v, head s id = some v ∧ e = taskTag s v ∧ w.rev = v.rev + 1) ∧
    s'.tasks.filter (fun v => v.task.id = id) = w :: s.tasks.filter (fun v => v.task.id = id) ∧
    (∀ j, j ≠ id → s'.tasks.filter (fun v => v.task.id = j) = s.tasks.filter (fun v => v.task.id = j)) ∧
    s'.blocks = s.blocks := by
  obtain ⟨v, hv, _, he, _, hw, hs⟩ := update_accepted id project e p ev reason s s' w h
  have hid : v.task.id = id := by
    have := List.find?_some hv
    simpa using this
  have hwid : w.task.id = id := by rw [hw]; simpa [merge] using hid
  refine ⟨⟨v, hv, he, by rw [hw]⟩, ?_, ?_, by rw [hs]⟩
  · simp [hs, hwid]
  · intro j hj
    simp [hs, hwid, Ne.symm hj]

/-- What an accepted block write is. -/
theorem no_lost_block_update (target : Option Nat) (name : Nat) (e : Option Etag) (text : Nat)
    (ev : Option (List Nat)) (reason q : Nat) (s s' : Store)
    (h : apply (.blockCas target name e text ev reason) s = some (s', .block q false)) :
    e = (blockHead s target name).map (blockTag s) ∧ q = nextSeq s ∧ s'.tasks = s.tasks ∧
    ∃ w, s'.blocks = w :: s.blocks ∧ w.seq = q ∧ w.target = target ∧ w.name = name ∧ w.text = text := by
  simp only [apply] at h
  split at h
  · simp at h
  · split at h
    · simp at h
    · rename_i he
      split at h
      · simp at h
      · split at h
        · simp at h
        · simp at h
          obtain ⟨h1, h2⟩ := h
          subst h1
          exact ⟨by simpa using he, h2.symm, rfl, _, rfl, h2, rfl, rfl, rfl⟩

/-- The legacy block writer never overwrites a block once compare-and-set is enabled. -/
theorem legacy_set_never_overwrites (target : Option Nat) (name text : Nat) (a : Bool) (s : Store)
    (v : BlockVersion) (h : blockHead s target name = some v) : apply (.blockSet target name text a) s = none := by
  simp [apply, h]

/-! ### Invariants of every reachable store -/

/-- The status rules, on one stored version. -/
def Task.Legal (t : Task) : Prop :=
  (t.status = .opened → t.blockedReason = none) ∧
  (t.status = .blocked → visible t.blockedReason = true ∧ blank t.nextAction = false) ∧
  (t.status = .done → visible t.resolution = true ∧ t.evidence ≠ [])

structure Wf (s : Store) : Prop where
  /-- Within one task, a newer version has a strictly greater revision. -/
  taskRevs : s.tasks.Pairwise (fun a b => a.task.id = b.task.id → b.rev < a.rev)
  /-- A task never changes project. -/
  taskProject : s.tasks.Pairwise (fun a b => a.task.id = b.task.id → a.task.project = b.task.project)
  taskPos : ∀ v ∈ s.tasks, 0 < v.rev
  /-- Block revisions strictly increase over ALL blocks. -/
  blockSeqs : s.blocks.Pairwise (fun a b => b.seq < a.seq)
  blockPos : ∀ v ∈ s.blocks, 0 < v.seq
  legal : ∀ v ∈ s.tasks, v.task.Legal

def Store.fresh (ident : Nat) : Store := { ident, tasks := [], blocks := [] }

theorem wf_fresh (ident : Nat) : Wf (Store.fresh ident) := by
  constructor <;> simp [Store.fresh]

theorem head_some_max {s : Store} (hs : Wf s) {id : Nat} {v : TaskVersion} (h : head s id = some v) :
    v ∈ s.tasks ∧ v.task.id = id ∧ ∀ w ∈ s.tasks, w.task.id = id → w.rev ≤ v.rev ∧ v.task.project = w.task.project := by
  have hid : v.task.id = id := by simpa using List.find?_some h
  refine ⟨List.mem_of_find?_eq_some h, hid, ?_⟩
  obtain ⟨_, as, bs, hl, has⟩ := List.find?_eq_some_iff_append.mp h
  have h1 := hs.taskRevs
  have h2 := hs.taskProject
  rw [hl] at h1 h2
  intro w hw hwid
  rw [hl] at hw
  rcases List.mem_append.mp hw with hw | hw
  · exact absurd hwid (by simpa using has w hw)
  · rcases List.mem_cons.mp hw with rfl | hw
    · exact ⟨Nat.le_refl _, rfl⟩
    · have a := (List.pairwise_cons.mp (List.pairwise_append.mp h1).2.1).1 w hw (by rw [hid, hwid])
      have b := (List.pairwise_cons.mp (List.pairwise_append.mp h2).2.1).1 w hw (by rw [hid, hwid])
      exact ⟨Nat.le_of_lt a, b⟩

theorem head_none {s : Store} {id : Nat} (h : head s id = none) : ∀ w ∈ s.tasks, w.task.id ≠ id := by
  intro w hw
  simpa using List.find?_eq_none.mp h w hw

theorem seq_lt_next {s : Store} (hs : Wf s) : ∀ v ∈ s.blocks, v.seq < nextSeq s := by
  intro v hv
  unfold nextSeq
  have := hs.blockSeqs
  split
  · rename_i h; rw [h] at hv; simp at hv
  · rename_i b bs h
    rw [h] at hv this
    rcases List.mem_cons.mp hv with rfl | hv
    · omega
    · have := (List.pairwise_cons.mp this).1 v hv; omega

theorem legal_merge {old : Task} {p : Patch} {ev : Option (List Nat)}
    (h : transitionError old p (merge old p ev) = none) : (merge old p ev).Legal := by
  unfold transitionError at h
  split at h
  · simp at h
  · split at h
    · simp at h
    · split at h
      · simp at h
      · rename_i hb
        split at h
        · simp at h
        · rename_i hd
          refine ⟨?_, ?_, ?_⟩
          · intro ho
            simp only [merge] at ho ⊢
            simp [ho]
          · intro ho
            simpa [ho] using hb
          · intro ho
            simpa [ho] using hd

theorem wf_push_block {s : Store} (hs : Wf s) (v : BlockVersion) (hv : v.seq = nextSeq s) :
    Wf { s with blocks := v :: s.blocks } := by
  refine ⟨hs.taskRevs, hs.taskProject, hs.taskPos, ?_, ?_, hs.legal⟩
  · refine List.pairwise_cons.mpr ⟨?_, hs.blockSeqs⟩
    intro w hw
    rw [hv]; exact seq_lt_next hs w hw
  · intro w hw
    rcases List.mem_cons.mp hw with rfl | hw
    · rw [hv]; unfold nextSeq; split <;> omega
    · exact hs.blockPos w hw

theorem wf_apply {op : Op} {s s' : Store} {r : Res} (hs : Wf s) (h : apply op s = some (s', r)) : Wf s' := by
  cases op with
  | raising _ _ => simp [apply] at h
  | flush => simp [apply] at h; exact h.1 ▸ hs
  | create id project title owner nextAction evidence =>
    simp only [apply] at h
    split at h
    · simp at h; exact h.1 ▸ hs
    · rename_i hn
      simp at h
      obtain ⟨h1, _⟩ := h
      subst h1
      have hno := head_none hn
      refine ⟨?_, ?_, ?_, hs.blockSeqs, hs.blockPos, ?_⟩
      · exact List.pairwise_cons.mpr ⟨fun w hw e => absurd e.symm (hno w hw), hs.taskRevs⟩
      · exact List.pairwise_cons.mpr ⟨fun w hw e => absurd e.symm (hno w hw), hs.taskProject⟩
      · intro w hw
        rcases List.mem_cons.mp hw with rfl | hw
        · exact Nat.one_pos
        · exact hs.taskPos w hw
      · intro w hw
        rcases List.mem_cons.mp hw with rfl | hw
        · exact ⟨fun _ => rfl, by simp, by simp⟩
        · exact hs.legal w hw
  | update id project e p ev reason =>
    cases r with
    | refused c t => exact refusal_changes_nothing _ _ _ _ _ h ▸ hs
    | block _ _ => exfalso; simp only [apply] at h; (repeat' split at h) <;> simp at h
    | legacy _ => exfalso; simp only [apply] at h; (repeat' split at h) <;> simp at h
    | task w u =>
      cases u with
      | true =>
        simp only [apply] at h
        repeat' split at h
        all_goals simp at h
        exact h.1 ▸ hs
      | false =>
        obtain ⟨v, hv, _, _, ht, hw, hs'⟩ := update_accepted id project e p ev reason s s' w h
        obtain ⟨hmem, hid, hmax⟩ := head_some_max hs hv
        have hwid : w.task.id = id := by rw [hw]; simpa [merge] using hid
        have hwp : w.task.project = v.task.project := by rw [hw]; rfl
        subst hs'
        refine ⟨?_, ?_, ?_, hs.blockSeqs, hs.blockPos, ?_⟩
        · refine List.pairwise_cons.mpr ⟨?_, hs.taskRevs⟩
          intro x hx e'
          have := (hmax x hx (by rw [← e', hwid])).1
          rw [hw]; simp only; omega
        · refine List.pairwise_cons.mpr ⟨?_, hs.taskProject⟩
          intro x hx e'
          rw [hwp]; exact (hmax x hx (by rw [← e', hwid])).2
        · intro x hx
          rcases List.mem_cons.mp hx with rfl | hx
          · rw [hw]; exact Nat.succ_pos _
          · exact hs.taskPos x hx
        · intro x hx
          rcases List.mem_cons.mp hx with rfl | hx
          · rw [hw]; exact legal_merge ht
          · exact hs.legal x hx
  | blockCas target name e text ev reason =>
    simp only [apply] at h
    repeat' split at h
    all_goals simp at h
    all_goals obtain ⟨h1, _⟩ := h
    all_goals subst h1
    all_goals first | exact hs | exact wf_push_block hs _ rfl
  | blockSet target name text a =>
    simp only [apply] at h
    split at h
    · simp at h
    · simp at h
      exact h.1 ▸ wf_push_block hs _ rfl

/-- `Step`: one operation that commits. `Reach s s'`: any number of them. -/
inductive Reach : Store → Store → Prop where
  | refl (s) : Reach s s
  | step {s s' s'' r} (op : Op) : Reach s s' → apply op s' = some (s'', r) → Reach s s''

/-- Every reachable store has strictly increasing revisions, tasks that never change project, and only legal
versions: an open task has no blocked reason, a blocked one has a reason and a next action, a done one has a
resolution and evidence. -/
theorem reachable_is_wf (ident : Nat) (s : Store) (h : Reach (Store.fresh ident) s) : Wf s := by
  generalize h0 : Store.fresh ident = s0 at h
  induction h with
  | refl => exact h0 ▸ wf_fresh ident
  | step op _ ha ih => exact wf_apply ih ha

theorem tasks_append {op : Op} {s s' : Store} {r : Res} (h : apply op s = some (s', r)) :
    (∃ l, s'.tasks = l ++ s.tasks) ∧ (∃ l, s'.blocks = l ++ s.blocks) ∧ s'.ident = s.ident := by
  cases op <;> simp only [apply] at h <;> (repeat' split at h) <;> simp at h <;> (try obtain ⟨h1, _⟩ := h) <;>
    (try subst h1) <;>
    first
      | exact ⟨⟨[], rfl⟩, ⟨[], rfl⟩, rfl⟩
      | exact ⟨⟨[_], rfl⟩, ⟨[], rfl⟩, rfl⟩
      | exact ⟨⟨[], rfl⟩, ⟨[_], rfl⟩, rfl⟩

/-- History is append-only: no committed version is ever rewritten or removed, and the store keeps its identity. -/
theorem history_is_append_only (s s' : Store) (h : Reach s s') :
    (∃ l, s'.tasks = l ++ s.tasks) ∧ (∃ l, s'.blocks = l ++ s.blocks) ∧ s'.ident = s.ident := by
  induction h with
  | refl => exact ⟨⟨[], rfl⟩, ⟨[], rfl⟩, rfl⟩
  | step op _ ha ih =>
    obtain ⟨⟨a, ha1⟩, ⟨b, hb1⟩, hi⟩ := ih
    obtain ⟨⟨c, hc⟩, ⟨d, hd⟩, hi'⟩ := tasks_append ha
    exact ⟨⟨c ++ a, by rw [hc, ha1, List.append_assoc]⟩, ⟨d ++ b, by rw [hd, hb1, List.append_assoc]⟩, by rw [hi', hi]⟩

/-- A stale tag is refused for ever: once task `id` has a version newer than the one the tag names, no update with that
tag is accepted, in this state or in any later one. Two writers holding the same tag: only the first one wins. -/
theorem stale_task_tag_refused (s s' : Store) (hs : Wf s) (hr : Reach s s') (id project : Nat) (v w : TaskVersion)
    (hw : w ∈ s.tasks) (hwi : w.task.id = id) (hlt : v.rev < w.rev)
    (p : Patch) (ev : Option (List Nat)) (reason : Nat) :
    ∃ code cur, apply (.update id project (taskTag s v) p ev reason) s' = some (s', .refused code cur) := by
  have wf' : Wf s' := by
    clear hw
    induction hr with
    | refl => exact hs
    | step op _ ha ih => exact wf_apply ih ha
  obtain ⟨⟨l, hl⟩, _, hi⟩ := history_is_append_only s s' hr
  have hw' : w ∈ s'.tasks := by rw [hl]; exact List.mem_append_right _ hw
  simp only [apply]
  split
  · exact ⟨_, _, rfl⟩
  · rename_i u hu
    have := (head_some_max wf' hu).2.2 w hw' hwi
    split
    · exact ⟨_, _, rfl⟩
    · split
      · exact ⟨_, _, rfl⟩
      · split
        · exact ⟨_, _, rfl⟩
        · rename_i hne
          simp [taskTag] at hne
          omega

/-- A block tag names one version of one block: sequences are shared by all blocks, so the project named `global` and
the global scope, whose tags spell the same scope, can never be confused. -/
theorem block_tag_identifies_version (s : Store) (hs : Wf s) (v w : BlockVersion) (hv : v ∈ s.blocks)
    (hw : w ∈ s.blocks) (h : blockTag s v = blockTag s w) : v = w := by
  have hseq : v.seq = w.seq := by simp [blockTag] at h; exact h.2.2
  have hp := hs.blockSeqs
  clear h
  induction hb : s.blocks generalizing s with
  | nil => rw [hb] at hv; simp at hv
  | cons b bs ih =>
    rw [hb] at hv hw hp
    obtain ⟨h1, h2⟩ := List.pairwise_cons.mp hp
    rcases List.mem_cons.mp hv with hv' | hv' <;> rcases List.mem_cons.mp hw with hw' | hw'
    · rw [hv', hw']
    · have := h1 w hw'; rw [← hv'] at this; omega
    · have := h1 v hv'; rw [← hw'] at this; omega
    · exact ih { s with blocks := bs } ⟨hs.taskRevs, hs.taskProject, hs.taskPos, h2, fun x hx => hs.blockPos x (by rw [hb]; exact List.mem_cons_of_mem _ hx),
        hs.legal⟩ hv' hw' h2 rfl

/-- CURRENT behaviour, kept as it is: reopening a done task without touching its resolution and its evidence keeps
both on the open task. -/
theorem reopened_task_keeps_its_resolution (s s' : Store) (w v : TaskVersion) (project reason : Nat)
    (hv : head s w.task.id = some v) (_hd : v.task.status = .done)
    (h : apply (.update w.task.id project (taskTag s v) { status := some .opened, reopen := true } none reason) s
      = some (s', .task w false)) :
    w.task.status = .opened ∧ w.task.resolution = v.task.resolution ∧ w.task.evidence = v.task.evidence := by
  obtain ⟨u, hu, _, _, _, hw, _⟩ := update_accepted _ _ _ _ _ _ _ _ _ h
  rw [hv] at hu
  cases hu
  rw [hw]
  exact ⟨rfl, rfl, rfl⟩

/-- A done task leaves `done` only through an explicit reopening, and only towards `open`. -/
theorem done_needs_explicit_reopen (s s' : Store) (id project reason : Nat) (e : Etag) (p : Patch)
    (ev : Option (List Nat)) (v w : TaskVersion) (hv : head s id = some v) (hd : v.task.status = .done)
    (h : apply (.update id project e p ev reason) s = some (s', .task w false)) (hw : w.task.status ≠ .done) :
    w.task.status = .opened ∧ p.reopen = true := by
  obtain ⟨u, hu, _, _, ht, hwe, _⟩ := update_accepted _ _ _ _ _ _ _ _ _ h
  rw [hv] at hu
  cases hu
  rw [hwe] at hw ⊢
  simp only at hw ⊢
  unfold transitionError at ht
  split at ht
  · simp at ht
  · rename_i h1
    split at ht
    · simp at ht
    · rename_i h2
      exact ⟨by simpa [hd, hw] using h1, by simpa [hd, hw] using h2⟩

/-! ### The two layers together -/

/-- A refused or unchanged call completes a receipt but leaves the tasks and blocks; a `failed`, `conflict` or
`noReplay` answer leaves everything (`not_done_changes_nothing`). -/
theorem submitted_refusal_keeps_domain (limit : Nat) (s s' : WorkSys) (k : Key) (x : Bool) (r : Request) (code : Code)
    (cur : Option Etag) (h : submit limit s k x r = (s', .done (.refused code cur))) : s'.dom = s.dom := by
  unfold submit exec at h
  split at h
  · (repeat' split at h) <;> simp at h
    rw [← h.1]
  · split at h
    · simp at h
    · rename_i d res ha
      simp at h
      obtain ⟨h1, h2⟩ := h
      subst h1
      exact refusal_changes_nothing r.op s.dom d code cur (h2 ▸ ha)

/-- When `memory_request_status` says `completed`, sending the call again would replay exactly that result. -/
theorem completed_status_means_replay (limit : Nat) (s : WorkSys) (k : Key) (x : Bool) (r : Request) (res : Res)
    (h : requestStatus s k r = .completed res) : submit limit s k x r = (s, .done res) := by
  unfold requestStatus at h
  split at h
  · simp at h
  · rename_i c hc
    split at h
    · simp at h
    · rename_i hn
      split at h
      · simp at h
      · rename_i he
        split at h
        · rename_i hx
          simp at h he
          rw [← h]
          exact replay_while_receipt_exists canonical limit s k c hc hx (by simpa using hn) r (by rw [he]) x _
        · simp at h

/-! ### Physical purge of a project (4.5.0, Lot 5) -/

/-- `memory-os-admin purge --project p`, on tasks and blocks: every version of every task and block of `p` goes, the
global blocks stay, and the store enters a new epoch. -/
def purgeProject (p : Nat) (s : Store) : Store :=
  { s with tasks := s.tasks.filter (fun v => v.task.project ≠ p), blocks := s.blocks.filter (fun v => v.target ≠ some p),
           epoch := s.epoch + 1 }

/-- The receipts it blanks: those of the project and the implicit ones of the engine's own scope (code 99). The code also
blanks an explicit receipt of a shared scope whose result names a purged item or task; that rule is NOT modelled: in
this model no shared-scope result names a task (task receipts are always in their project's scope). -/
def purgedReceipt (p : Nat) (r : Receipt Request Res) : Bool :=
  r.key.scope = some p || (r.key.scope = some 99 && !r.explicit)

def purgeSys (p : Nat) (s : WorkSys) : WorkSys :=
  step canonical 0 s (.purge (purgedReceipt p) (purgeProject p s.dom))

theorem wf_purge {s : Store} (p : Nat) (hs : Wf s) : Wf (purgeProject p s) := by
  refine ⟨hs.taskRevs.sublist List.filter_sublist, hs.taskProject.sublist List.filter_sublist, ?_,
    hs.blockSeqs.sublist List.filter_sublist, ?_, ?_⟩
  · intro v hv; exact hs.taskPos v (List.mem_filter.mp hv).1
  · intro v hv; exact hs.blockPos v (List.mem_filter.mp hv).1
  · intro v hv; exact hs.legal v (List.mem_filter.mp hv).1

/-- Operations and purges. -/
inductive ReachP : Store → Store → Prop where
  | refl (s) : ReachP s s
  | step {s s' s'' r} (op : Op) : ReachP s s' → apply op s' = some (s'', r) → ReachP s s''
  | purge {s s'} (p : Nat) : ReachP s s' → ReachP s (purgeProject p s')

/-- Purges keep every rule of `reachable_is_wf`: strictly increasing revisions, legal versions. -/
theorem purged_stores_are_wf (ident : Nat) (s : Store) (h : ReachP (Store.fresh ident) s) : Wf s := by
  generalize h0 : Store.fresh ident = s0 at h
  induction h with
  | refl => exact h0 ▸ wf_fresh ident
  | step op _ ha ih => exact wf_apply ih ha
  | purge p _ ih => exact wf_purge p ih

/-- A tag issued before a purge is never accepted after it, even for a task re-created under the same id, or a block
whose freed sequence number was given again: the epoch is part of every tag. -/
theorem old_epoch_tags_refused (s : Store) (i e c rev : Nat) (o : Obj) (he : e ≠ s.epoch) :
    (∀ id project p ev reason, ∃ code cur, apply (.update id project (.tag i e c o rev) p ev reason) s =
      some (s, .refused code cur)) ∧
    (∀ target name text ev reason, ∃ code cur, apply (.blockCas target name (some (.tag i e c o rev)) text ev reason) s =
      some (s, .refused code cur)) := by
  constructor
  · intro id project p ev reason
    simp only [apply]
    split
    · exact ⟨_, _, rfl⟩
    · split
      · exact ⟨_, _, rfl⟩
      · split
        · exact ⟨_, _, rfl⟩
        · split
          · exact ⟨_, _, rfl⟩
          · rename_i hne; simp [taskTag] at hne; exact absurd hne.2.1 he
  · intro target name text ev reason
    simp only [apply]
    split
    · exact ⟨_, _, rfl⟩
    · split
      · exact ⟨_, _, rfl⟩
      · rename_i hne
        exfalso
        cases hb : blockHead s target name <;> simp [hb, blockTag] at hne
        exact he hne.2.1

/-! ### Witnesses -/
namespace WorkExample

def k (n : Nat) : Key := { scope := some 1, rid := n }
def sys0 : WorkSys := { dom := Store.fresh 7, receipts := [], counter := 0 }
def req (op : Op) (variant : Nat := 0) : Request := { op, sentProject := 1, variant }
def go (s : WorkSys) (n : Nat) (op : Op) : WorkSys := (submit 256 s (k n) true (req op)).1
def t1 (rev : Nat) : Etag := .tag 7 0 1 (.task 5) rev

def s1 := go sys0 1 (.create 5 1 10 none 11 [])
def closeIt : Op := .update 5 1 (t1 1) { status := some .done, resolution := some (some 20) } (some [3]) 30
def s2 := go s1 2 closeIt
def reopenIt : Op := .update 5 1 (t1 2) { status := some .opened, reopen := true } none 31
def s3 := go s2 3 reopenIt

/-- A real life: created, done, reopened; the open task still shows resolution 20 and evidence 3. -/
theorem witness_reopen : s3.dom.tasks.map (fun v => (v.rev, v.task.status, v.task.resolution, v.task.evidence)) =
    [(3, .opened, some 20, [3]), (2, .done, some 20, [3]), (1, .opened, none, [])] := by decide

/-- Two writers with the same tag: the second one is refused and shown the new tag. -/
theorem witness_one_winner : (submit 256 s2 (k 9) true (req (.update 5 1 (t1 1) { title := some 12 } none 30))).2 =
    .done (.refused .revisionConflict (some (t1 2))) := by decide

theorem witness_reopen_required :
    (submit 256 s2 (k 9) true (req (.update 5 1 (t1 2) { status := some .opened } none 30))).2 =
    .done (.refused .reopenRequired none) := by decide

theorem witness_reachable : Reach (Store.fresh 7) s1.dom ∧ s1.dom.tasks ≠ [] :=
  ⟨.step (.create 5 1 10 none 11 []) (.refl _) (by rfl), by decide⟩

/-- `stale_task_tag_refused` applied: version 1 is stale once version 2 exists, whatever the patch. -/
theorem witness_stale (p : Patch) : ∃ code cur,
    apply (.update 5 1 (t1 1) p none 30) s2.dom = some (s2.dom, .refused code cur) :=
  stale_task_tag_refused s2.dom s2.dom
    (reachable_is_wf 7 s2.dom (.step closeIt (.step (.create 5 1 10 none 11 []) (.refl _) rfl) rfl)) (.refl _) 5 1
    { rev := 1, task := { id := 5, project := 1, title := 10, status := .opened, owner := none, nextAction := 11,
                          blockedReason := none, resolution := none, evidence := [] } }
    { rev := 2, task := { id := 5, project := 1, title := 10, status := .done, owner := none, nextAction := 11,
                          blockedReason := none, resolution := some 20, evidence := [3] } }
    (by decide) rfl (by decide) p none 30

theorem witness_completed : ∃ v, requestStatus s2 (k 2) (req closeIt) = .completed (.task v false) ∧ v.rev = 2 :=
  ⟨_, rfl, rfl⟩

/-- A refusal is recorded: the same id replays the refusal even after the tag has become right. -/
theorem recorded_refusal_is_replayed :
    let early := go s1 8 (.update 5 1 (t1 2) { title := some 12 } none 30)
    let later := go early 2 closeIt
    (submit 256 later (k 8) true (req (.update 5 1 (t1 2) { title := some 12 } none 30))).2 =
      .done (.refused .revisionConflict (some (t1 1))) ∧
    (submit 256 later (k 9) true (req (.update 5 1 (t1 2) { title := some 12 } none 30))).2 ≠
      .done (.refused .revisionConflict (some (t1 1))) := by decide

/-- `memory_request_status` is stricter than the replay: the same call with its defaults written out replays, yet its
status is `conflict`. -/
theorem status_is_stricter_than_replay :
    (submit 256 s1 (k 1) true (req (.create 5 1 10 none 11 []) 1)).2 = (submit 256 sys0 (k 1) true (req (.create 5 1 10 none 11 []))).2 ∧
    requestStatus s1 (k 1) (req (.create 5 1 10 none 11 []) 1) = .conflict := by decide

/-- GAP: in a task patch, `resolution: null` (clear it) and no `resolution` (keep it) have the same fingerprint. Sent with
an id already used for the other one, the call is not a `request_conflict`: it replays the first answer, and the
field is not cleared. Same for `owner` and `blocked_reason`. No double effect, but a silent one. -/
theorem null_and_absent_share_a_fingerprint :
    let keep := req (.update 5 1 (t1 2) { title := some 12 } none 30)
    let clear := req (.update 5 1 (t1 2) { title := some 12, owner := some none } none 30)
    keep ≠ clear ∧ canonical keep = canonical clear ∧
    (submit 256 (go s2 4 keep.op) (k 4) true clear).2 = (submit 256 s2 (k 4) true keep).2 := by decide

/-- Real divergences are refused. -/
theorem witness_divergence_refused :
    (submit 256 s2 (k 2) true (req (.update 5 1 (t1 1) { status := some .done, resolution := some (some 21) } (some [3]) 30))).2 =
      .conflict := by decide

/-- The project named `global` (code 0) and the global scope: same name, two blocks, two different tags. -/
def b1 := go sys0 1 (.blockCas none 4 none 40 none 30)
def b2 := go b1 2 (.blockCas (some 0) 4 none 41 none 30)
theorem witness_global_name : b2.dom.blocks.map (fun v => blockTag b2.dom v) =
    [.tag 7 0 0 (.block 4) 2, .tag 7 0 0 (.block 4) 1] := by decide

/-- The legacy writer cuts a long text where compare-and-set refuses it. -/
theorem legacy_truncates_where_cas_refuses :
    apply (.blockSet none 4 150 false) (Store.fresh 7) =
      some ({ Store.fresh 7 with blocks := [{ seq := 1, target := none, name := 4, text := 250, evidence := [] }] },
            .legacy true) ∧
    apply (.blockCas none 4 none 150 none 30) (Store.fresh 7) = some (Store.fresh 7, .refused .blockTooLarge none) := by
  decide

/-- Purge project 1 after its task was closed: the task is gone, the old tag is refused after the task is created
again under the same id, and both receipts of project 1 answer `request_purged`. -/
def p3 := go (purgeSys 1 s2) 6 (.create 5 1 10 none 11 [])
theorem witness_purge :
    p3.dom.tasks.map (·.rev) = [1] ∧ p3.dom.epoch = 1 ∧
    (submit 256 p3 (k 9) true (req (.update 5 1 (t1 1) { title := some 12 } none 30))).2 =
      .done (.refused .revisionConflict (some (.tag 7 1 1 (.task 5) 1))) ∧
    (submit 256 p3 (k 2) true (req closeIt)).2 = .purged ∧ requestStatus p3 (k 1) (req (.create 5 1 10 none 11 [])) = .purged := by
  decide
theorem witness_purged_wf : ReachP (Store.fresh 7) (purgeProject 1 s1.dom) ∧ (purgeProject 1 s1.dom).epoch = 1 :=
  ⟨.purge 1 (.step (.create 5 1 10 none 11 []) (.refl _) rfl), rfl⟩
theorem witness_old_epoch : ∃ code cur,
    apply (.update 5 1 (t1 1) { title := some 12 } none 30) p3.dom = some (p3.dom, .refused code cur) :=
  (old_epoch_tags_refused p3.dom 7 0 1 1 (.task 5) (by decide)).1 5 1 _ none 30

theorem witness_legacy_refused : apply (.blockSet none 4 41 false) b1.dom = none := by decide

end WorkExample
end MemoryOS
