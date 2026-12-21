/-
4.5.0, Lot 8. Validity windows of facts: `replaces`, single-valued identities, the view at a date.

Models `fact_updates.validate_replacements/replacement_sweep/duplicate_compatible`, the per-fact loop of
`MemoryV4._add_normalized_facts` with the 3-impact guard of `corrections.guard` (uncontrolled call, one fact),
`forget`, `temporal.is_valid_at` and `retrieval._passes_filters`. Times are integers: floats, NaN and date parsing are
out of the model. Only VALIDITY time is modelled: no query "as known on date X" exists in the code.
-/
namespace MemoryOS.Temporal

structure Ident where
  subject : Nat
  predicate : Nat
  single : Bool
deriving DecidableEq, Repr

structure Fact where
  id : Nat
  project : Nat
  /-- `kind == "fact"`; the other kinds never replace nor are replaced. -/
  isFact : Bool
  /-- Class of the normalized text (`equivalent_assertions`). -/
  text : Nat
  /-- `fact_updates.start`: `valid_from`, or `event_time` when `valid_from` is absent. -/
  start : Int
  /-- `valid_from` is absent: only in records older than the engine, which always writes it. -/
  legacy : Bool
  fin : Option Int
  closedBy : Option Nat
  ident : Option Ident
  replaces : List Nat
  deleted : Bool
  /-- `created_at`, the first tie-break of the sweep. -/
  created : Int
deriving DecidableEq, Repr

/-- The stored items, in insertion order. -/
abbrev Mem := List Fact

def find (m : Mem) (i : Nat) : Option Fact := m.find? (fun f => f.id = i)

/-! ### The sweep -/

/-- Sort key of `replacement_sweep`: (start, created_at, id). -/
def keyLt (a b : Fact) : Bool :=
  a.start < b.start || (a.start = b.start && (a.created < b.created || (a.created = b.created && a.id < b.id)))

/-- The first fact of `l` in sweep order. -/
def first : List Fact → Option Fact
  | [] => none
  | a :: l => match first l with
    | none => some a
    | some b => if keyLt b a then some b else some a

def isSingle (f : Fact) : Bool := (f.ident.map (·.single)).getD false

/-- `new` explicitly replaces `old`, and begins strictly later. -/
def replacesLater (old new : Fact) : Bool :=
  new.replaces.contains old.id && new.project = old.project && old.start < new.start

/-- `new` is a strictly later state of the single-valued identity of `old`. -/
def laterState (old new : Fact) : Bool :=
  isSingle old && new.ident = old.ident && new.project = old.project && old.start < new.start

/-- The successor chosen for `old` among the swept facts: the first explicit one, unless a state begins before it. -/
def successor (sel : List Fact) (old : Fact) : Option Fact :=
  match first (sel.filter (replacesLater old)), first (sel.filter (laterState old)) with
  | none, s => s
  | some e, none => some e
  | some e, some s => if s.start < e.start then some s else some e

def endsBy (f : Fact) (t : Int) : Bool := match f.fin with | none => false | some e => e ≤ t

def closeWith (f : Fact) : Option Fact → Fact
  | none => f
  | some n => if endsBy f n.start then f else { f with fin := some n.start, closedBy := some n.id }

/-- Which facts a sweep looks at: never a deleted one, only `kind == "fact"`. -/
def eligible (p : Fact → Bool) (f : Fact) : Bool := !f.deleted && f.isFact && p f

def sweep (p : Fact → Bool) (m : Mem) : Mem :=
  let sel := m.filter (eligible p)
  m.map (fun f => if eligible p f then closeWith f (successor sel f) else f)

/-- The (replaced, successor) pairs a sweep reports. -/
def impacts (p : Fact → Bool) (m : Mem) : List (Nat × Nat) :=
  let sel := m.filter (eligible p)
  sel.filterMap (fun f => match successor sel f with
    | none => none
    | some n => if endsBy f n.start then none else some (f.id, n.id))

/-- The focus of `add_facts`: the new fact, its targets and, if single-valued, the facts of its identity. -/
def focus (n f : Fact) : Bool :=
  f.project = n.project && (f.id = n.id || n.replaces.contains f.id || (isSingle n && f.ident = n.ident))

/-! ### Writes -/

inductive Refusal where
  | duplicateId | emptyWindow | badTarget | notLater | targetEnded | tooManyImpacts
deriving DecidableEq, Repr

def targetError (m : Mem) (n : Fact) : List Nat → Option Refusal
  | [] => none
  | i :: is => match find m i with
    | none => some .badTarget
    | some old =>
      if old.deleted || !old.isFact || old.project ≠ n.project then some .badTarget
      else if n.start ≤ old.start then some .notLater
      else if endsBy old n.start then some .targetEnded
      else targetError m n is

def emptyWindow (f : Fact) : Bool := endsBy f f.start

/-- 4.5.0 (Lot 1): a window that holds no instant is refused for EVERY fact, `empty_validity_window`. -/
def validate (m : Mem) (n : Fact) : Option Refusal :=
  if emptyWindow n then some .emptyWindow
  else targetError m n n.replaces

/-- `duplicate_compatible a b` and the same text: `b` adds nothing to the stored `a`. -/
def duplicates (a b : Fact) : Bool :=
  !a.deleted && a.project = b.project && a.isFact = b.isFact && a.ident = b.ident && a.text = b.text &&
  b.replaces.isEmpty && a.closedBy.isNone && b.closedBy.isNone && a.fin = b.fin &&
  (a.fin.isNone || a.start = b.start) && a.start ≤ b.start

inductive Added where
  | added (pairs : List (Nat × Nat))
  | deduped (id : Nat)
  | refused (r : Refusal)
deriving DecidableEq, Repr

/-- What the engine builds before storing: `valid_from` always written, not deleted, not closed. -/
def Fact.built (f : Fact) : Fact := { f with legacy := false, deleted := false, closedBy := none }

/-- `add_facts` of one fact. -/
def add (m : Mem) (raw : Fact) : Mem × Added :=
  let n := raw.built
  -- The window is judged first, with the call (`refuse_empty_windows`), before the facts are built.
  if emptyWindow n then (m, .refused .emptyWindow)
  else if (find m n.id).isSome then (m, .refused .duplicateId)
  else match validate m n with
  | some r => (m, .refused r)
  | none => match m.find? (fun a => duplicates a n) with
    | some a => (m, .deduped a.id)
    | none =>
      if n.isFact && (isSingle n || !n.replaces.isEmpty) then
        let m' := m ++ [n]
        let pairs := impacts (focus n) m'
        if pairs.length > 3 then (m, .refused .tooManyImpacts) else (sweep (focus n) m', .added pairs)
      else (m ++ [n], .added [])

/-- `forget`: a tombstone. It reopens nothing. -/
def forget (m : Mem) (i project : Nat) : Mem :=
  m.map (fun f => if f.id = i && f.project = project then { f with deleted := true } else f)

/-! ### The view at a date -/

def validAt (f : Fact) (t : Int) : Bool := (f.legacy || f.start ≤ t) && !endsBy f t

/-- `_passes_filters` with `at_time = t`, every kind. -/
def shown (project : Nat) (t : Int) (f : Fact) : Bool := !f.deleted && f.project = project && validAt f t

def view (m : Mem) (project : Nat) (t : Int) : List Nat := (m.filter (shown project t)).map (·.id)

/-! ### Invariants -/

/-- A window end `e` is no later than `t`. -/
theorem endsBy_iff (f : Fact) (t : Int) : endsBy f t = true ↔ ∃ e, f.fin = some e ∧ e ≤ t := by
  unfold endsBy; split <;> rename_i h <;> simp [h]

/-- `g` is `f`, possibly closed earlier and possibly forgotten: nothing else may differ. -/
structure Later (f g : Fact) : Prop where
  id : g.id = f.id
  project : g.project = f.project
  isFact : g.isFact = f.isFact
  text : g.text = f.text
  start : g.start = f.start
  legacy : g.legacy = f.legacy
  ident : g.ident = f.ident
  replaces : g.replaces = f.replaces
  created : g.created = f.created
  /-- An end never moves later, hence never disappears. -/
  fin : ∀ e, f.fin = some e → ∃ e', g.fin = some e' ∧ e' ≤ e
  deleted : f.deleted = true → g.deleted = true

theorem Later.same (f : Fact) : Later f f :=
  ⟨rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, fun e h => ⟨e, h, Int.le_refl _⟩, fun h => h⟩

theorem Later.trans {f g h : Fact} (a : Later f g) (b : Later g h) : Later f h := by
  refine ⟨b.id.trans a.id, b.project.trans a.project, b.isFact.trans a.isFact, b.text.trans a.text,
    b.start.trans a.start, b.legacy.trans a.legacy, b.ident.trans a.ident, b.replaces.trans a.replaces,
    b.created.trans a.created, ?_, fun x => b.deleted (a.deleted x)⟩
  intro e he
  obtain ⟨e1, h1, l1⟩ := a.fin e he
  obtain ⟨e2, h2, l2⟩ := b.fin e1 h1
  exact ⟨e2, h2, Int.le_trans l2 l1⟩

theorem closeWith_later (f : Fact) (o : Option Fact) : Later f (closeWith f o) := by
  unfold closeWith
  split
  · exact Later.same f
  · rename_i n
    split
    · exact Later.same f
    · rename_i h
      refine ⟨rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, ?_, fun h => h⟩
      intro e he
      refine ⟨_, rfl, ?_⟩
      simp [endsBy, he] at h
      omega

theorem closeWith_deleted (f : Fact) (o : Option Fact) : (closeWith f o).deleted = f.deleted := by
  unfold closeWith; split <;> (try split) <;> rfl

theorem first_mem {l : List Fact} {a : Fact} (h : first l = some a) : a ∈ l := by
  induction l generalizing a with
  | nil => simp [first] at h
  | cons b l ih =>
    unfold first at h
    split at h
    · simp at h; simp [h]
    · rename_i c hc
      split at h <;> simp at h <;> subst h
      · exact List.mem_cons_of_mem _ (ih hc)
      · exact List.mem_cons_self

theorem first_none {l : List Fact} (h : first l = none) : l = [] := by
  cases l with
  | nil => rfl
  | cons b l => unfold first at h; split at h <;> (try split at h) <;> simp at h

/-- Nothing in the list begins before the first one. -/
theorem first_le {l : List Fact} {a : Fact} (h : first l = some a) : ∀ b ∈ l, a.start ≤ b.start := by
  induction l generalizing a with
  | nil => simp
  | cons c l ih =>
    unfold first at h
    intro b hb
    split at h
    · rename_i hn
      have := first_none hn
      simp at h; subst h; subst this
      simp at hb; subst hb; exact Int.le_refl _
    · rename_i d hd
      have hdb := ih hd
      split at h <;> rename_i hk <;> simp at h <;> subst h
      · rcases List.mem_cons.mp hb with rfl | hb
        · simp [keyLt] at hk; omega
        · exact hdb b hb
      · rcases List.mem_cons.mp hb with rfl | hb
        · exact Int.le_refl _
        · have := hdb b hb
          simp [keyLt] at hk; omega

theorem successor_spec {sel : List Fact} {old n : Fact} (h : successor sel old = some n) :
    n ∈ sel ∧ old.start < n.start ∧ n.project = old.project ∧
      (n.replaces.contains old.id = true ∨ (isSingle old = true ∧ n.ident = old.ident)) := by
  have hex : ∀ x, first (sel.filter (replacesLater old)) = some x → x ∈ sel ∧ old.start < x.start ∧
      x.project = old.project ∧ x.replaces.contains old.id = true := by
    intro x hx
    have := first_mem hx
    simp only [List.mem_filter, replacesLater, Bool.and_eq_true, decide_eq_true_eq] at this
    exact ⟨this.1, this.2.2, this.2.1.2, this.2.1.1⟩
  have hst : ∀ x, first (sel.filter (laterState old)) = some x → x ∈ sel ∧ old.start < x.start ∧
      x.project = old.project ∧ isSingle old = true ∧ x.ident = old.ident := by
    intro x hx
    have := first_mem hx
    simp only [List.mem_filter, laterState, Bool.and_eq_true, decide_eq_true_eq] at this
    exact ⟨this.1, this.2.2, this.2.1.2, this.2.1.1.1, this.2.1.1.2⟩
  unfold successor at h
  split at h
  · obtain ⟨a, b, c, d⟩ := hst n h; exact ⟨a, b, c, .inr d⟩
  · rename_i e he _
    simp at h; subst h
    obtain ⟨a, b, c, d⟩ := hex _ he; exact ⟨a, b, c, .inl d⟩
  · rename_i e s he hs
    split at h <;> simp at h <;> subst h
    · obtain ⟨a, b, c, d⟩ := hst _ hs; exact ⟨a, b, c, .inr d⟩
    · obtain ⟨a, b, c, d⟩ := hex _ he; exact ⟨a, b, c, .inl d⟩

/-- The chosen successor begins no later than any candidate. -/
theorem successor_le {sel : List Fact} {old n b : Fact} (h : successor sel old = some n) (hb : b ∈ sel)
    (hc : replacesLater old b = true ∨ laterState old b = true) : n.start ≤ b.start := by
  have e1 : ∀ x, first (sel.filter (replacesLater old)) = some x → replacesLater old b = true → x.start ≤ b.start :=
    fun x hx hr => first_le hx b (List.mem_filter.mpr ⟨hb, hr⟩)
  have e2 : ∀ x, first (sel.filter (laterState old)) = some x → laterState old b = true → x.start ≤ b.start :=
    fun x hx hr => first_le hx b (List.mem_filter.mpr ⟨hb, hr⟩)
  have n1 : first (sel.filter (replacesLater old)) = none → ¬ replacesLater old b = true := by
    intro hx hr
    have := first_none hx
    exact List.not_mem_nil (this ▸ List.mem_filter.mpr ⟨hb, hr⟩)
  have n2 : first (sel.filter (laterState old)) = none → ¬ laterState old b = true := by
    intro hx hr
    have := first_none hx
    exact List.not_mem_nil (this ▸ List.mem_filter.mpr ⟨hb, hr⟩)
  unfold successor at h
  split at h
  · rename_i hx
    rcases hc with hc | hc
    · exact absurd hc (n1 hx)
    · exact e2 n h hc
  · rename_i e he hs
    simp at h; subst h
    rcases hc with hc | hc
    · exact e1 _ he hc
    · exact absurd hc (n2 hs)
  · rename_i e s he hs
    split at h <;> simp at h <;> subst h
    · rcases hc with hc | hc
      · have := e1 _ he hc; omega
      · exact e2 _ hs hc
    · rcases hc with hc | hc
      · exact e1 _ he hc
      · have := e2 _ hs hc; omega

theorem successor_exists {sel : List Fact} {old b : Fact} (hb : b ∈ sel)
    (hc : replacesLater old b = true ∨ laterState old b = true) : ∃ n, successor sel old = some n := by
  cases h : successor sel old with
  | some n => exact ⟨n, rfl⟩
  | none =>
    exfalso
    unfold successor at h
    split at h
    · rename_i hx
      rcases hc with hc | hc
      · exact List.not_mem_nil (first_none hx ▸ List.mem_filter.mpr ⟨hb, hc⟩)
      · exact List.not_mem_nil (first_none h ▸ List.mem_filter.mpr ⟨hb, hc⟩)
    · simp at h
    · split at h <;> simp at h

/-- What every reachable memory satisfies. -/
structure Good (m : Mem) : Prop where
  ids : m.Pairwise (fun a b => a.id ≠ b.id)
  /-- The engine writes `valid_from` on every record. -/
  dated : ∀ f ∈ m, f.legacy = false
  /-- A `replaces` points to an existing, strictly earlier fact of the same project, closed no later than the
  replacement begins. -/
  links : ∀ n ∈ m, ∀ i ∈ n.replaces, ∃ o ∈ m, o.id = i ∧ o.start < n.start ∧ o.project = n.project ∧
    (n.isFact = true → endsBy o n.start = true)
  /-- The closing fact exists and begins strictly later. -/
  closers : ∀ o ∈ m, ∀ i, o.closedBy = some i → ∃ n ∈ m, n.id = i ∧ o.start < n.start
  /-- Two live facts of one single-valued identity: the earlier one ends before the later one begins. -/
  states : ∀ a ∈ m, ∀ b ∈ m, a.deleted = false → b.deleted = false → a.isFact = true → b.isFact = true →
    laterState a b = true → endsBy a b.start = true
  /-- Every fact is valid at some instant (4.5.0: for every kind, with or without identity). -/
  windows : ∀ f ∈ m, emptyWindow f = false

theorem good_empty : Good [] := by constructor <;> simp

theorem endsBy_mono {f g : Fact} (h : Later f g) {t : Int} (he : endsBy f t = true) : endsBy g t = true := by
  obtain ⟨e, h1, h2⟩ := (endsBy_iff f t).mp he
  obtain ⟨e', h3, h4⟩ := h.fin e h1
  exact (endsBy_iff g t).mpr ⟨e', h3, Int.le_trans h4 h2⟩

theorem laterState_congr {a b a' b' : Fact} (ha : Later a a') (hb : Later b b') :
    laterState a' b' = laterState a b := by
  simp [laterState, isSingle, ha.ident, hb.ident, ha.project, hb.project, ha.start, hb.start]

/-- The per-fact function of a sweep. -/
def swept (p : Fact → Bool) (m : Mem) (f : Fact) : Fact :=
  if eligible p f then closeWith f (successor (m.filter (eligible p)) f) else f

theorem sweep_eq (p : Fact → Bool) (m : Mem) : sweep p m = m.map (swept p m) := rfl

theorem swept_later (p : Fact → Bool) (m : Mem) (f : Fact) : Later f (swept p m f) := by
  unfold swept; split
  · exact closeWith_later f _
  · exact Later.same f

theorem swept_deleted (p : Fact → Bool) (m : Mem) (f : Fact) : (swept p m f).deleted = f.deleted := by
  unfold swept; split
  · exact closeWith_deleted f _
  · rfl

theorem swept_end (p : Fact → Bool) (m : Mem) (f : Fact) : (swept p m f).fin = f.fin ∧ (swept p m f).closedBy = f.closedBy ∨
    ∃ n ∈ m, f.start < n.start ∧ (swept p m f).fin = some n.start ∧ (swept p m f).closedBy = some n.id := by
  unfold swept
  split
  · unfold closeWith
    split
    · exact .inl ⟨rfl, rfl⟩
    · rename_i n hn
      split
      · exact .inl ⟨rfl, rfl⟩
      · have := successor_spec hn
        exact .inr ⟨n, (List.mem_filter.mp this.1).1, this.2.1, rfl, rfl⟩
  · exact .inl ⟨rfl, rfl⟩

/-- After a sweep that looks at both facts, a replaced or superseded fact has ended. -/
theorem swept_closed (p : Fact → Bool) (m : Mem) (a b : Fact) (hb : b ∈ m) (ea : eligible p a = true)
    (eb : eligible p b = true) (h : replacesLater a b = true ∨ laterState a b = true) :
    endsBy (swept p m a) b.start = true := by
  have hb' : b ∈ m.filter (eligible p) := List.mem_filter.mpr ⟨hb, eb⟩
  obtain ⟨n, hn⟩ := successor_exists hb' h
  have hle := successor_le hn hb' h
  unfold swept
  rw [ite_eq_left ea, hn]
  simp only [closeWith]
  split
  · rename_i he
    obtain ⟨e, h1, h2⟩ := (endsBy_iff _ _).mp he
    exact (endsBy_iff _ _).mpr ⟨e, h1, Int.le_trans h2 hle⟩
  · exact (endsBy_iff _ _).mpr ⟨_, rfl, hle⟩

/-- The conditions left to prove once the shape of the new memory is known: `f ↦ g f` with `Later f (g f)`. -/
theorem good_map {m : Mem} (g : Fact → Fact) (hl : ∀ f ∈ m, Later f (g f))
    (hids : m.Pairwise (fun a b => a.id ≠ b.id)) (hd : ∀ f ∈ m, f.legacy = false)
    (hlinks : ∀ n ∈ m, ∀ i ∈ n.replaces, ∃ o ∈ m, o.id = i ∧ o.start < n.start ∧ o.project = n.project ∧
      (n.isFact = true → endsBy (g o) n.start = true))
    (hclosers : ∀ o ∈ m, ∀ i, (g o).closedBy = some i → ∃ n ∈ m, n.id = i ∧ o.start < n.start)
    (hstates : ∀ a ∈ m, ∀ b ∈ m, (g a).deleted = false → (g b).deleted = false → a.isFact = true → b.isFact = true →
      laterState a b = true → endsBy (g a) b.start = true)
    (hwin : ∀ f ∈ m, emptyWindow (g f) = false) :
    Good (m.map g) := by
  have back : ∀ x ∈ m.map g, ∃ f ∈ m, g f = x := fun x hx => List.mem_map.mp hx
  constructor
  · rw [List.pairwise_map]
    refine List.Pairwise.imp_of_mem ?_ hids
    intro a b ha hb hab
    rw [(hl a ha).id, (hl b hb).id]; exact hab
  · intro x hx
    obtain ⟨f, hf, rfl⟩ := back x hx
    rw [(hl f hf).legacy]; exact hd f hf
  · intro x hx i hi
    obtain ⟨n, hn, rfl⟩ := back x hx
    rw [(hl n hn).replaces] at hi
    obtain ⟨o, ho, h1, h2, h3, h4⟩ := hlinks n hn i hi
    refine ⟨g o, List.mem_map.mpr ⟨o, ho, rfl⟩, ?_, ?_, ?_, ?_⟩
    · rw [(hl o ho).id]; exact h1
    · rw [(hl o ho).start, (hl n hn).start]; exact h2
    · rw [(hl o ho).project, (hl n hn).project]; exact h3
    · rw [(hl n hn).isFact, (hl n hn).start]; exact h4
  · intro x hx i hi
    obtain ⟨o, ho, rfl⟩ := back x hx
    obtain ⟨n, hn, h1, h2⟩ := hclosers o ho i hi
    refine ⟨g n, List.mem_map.mpr ⟨n, hn, rfl⟩, ?_, ?_⟩
    · rw [(hl n hn).id]; exact h1
    · rw [(hl n hn).start, (hl o ho).start]; exact h2
  · intro x hx y hy dx dy fx fy hs
    obtain ⟨a, ha, rfl⟩ := back x hx
    obtain ⟨b, hb, rfl⟩ := back y hy
    rw [laterState_congr (hl a ha) (hl b hb)] at hs
    rw [(hl b hb).start]
    exact hstates a ha b hb dx dy ((hl a ha).isFact ▸ fx) ((hl b hb).isFact ▸ fy) hs
  · intro x hx
    obtain ⟨f, hf, rfl⟩ := back x hx
    exact hwin f hf

theorem swept_window (p : Fact → Bool) (m : Mem) (f : Fact) (h : emptyWindow f = false) :
    emptyWindow (swept p m f) = false := by
  rcases swept_end p m f with ⟨h1, _⟩ | ⟨n, _, hlt, h1, _⟩
  · simpa [emptyWindow, endsBy, h1, (swept_later p m f).start] using h
  · simp [emptyWindow, endsBy, h1, (swept_later p m f).start]; omega

theorem swept_closer (p : Fact → Bool) (m : Mem) (hc : ∀ o ∈ m, ∀ i, o.closedBy = some i → ∃ n ∈ m, n.id = i ∧ o.start < n.start) :
    ∀ o ∈ m, ∀ i, (swept p m o).closedBy = some i → ∃ n ∈ m, n.id = i ∧ o.start < n.start := by
  intro o ho i hi
  rcases swept_end p m o with ⟨_, h2⟩ | ⟨n, hn, hlt, _, h2⟩
  · rw [h2] at hi; exact hc o ho i hi
  · rw [h2] at hi; simp at hi; exact ⟨n, hn, hi, hlt⟩

/-- Any sweep keeps the invariants. -/
theorem good_sweep {m : Mem} (p : Fact → Bool) (h : Good m) : Good (sweep p m) := by
  rw [sweep_eq]
  refine good_map _ (fun f _ => swept_later p m f) h.ids h.dated ?_ (swept_closer p m h.closers) ?_
    (fun f hf => swept_window p m f (h.windows f hf))
  · intro n hn i hi
    obtain ⟨o, ho, h1, h2, h3, h4⟩ := h.links n hn i hi
    exact ⟨o, ho, h1, h2, h3, fun x => endsBy_mono (swept_later p m o) (h4 x)⟩
  · intro a ha b hb da db fa fb hs
    rw [swept_deleted] at da db
    exact endsBy_mono (swept_later p m a) (h.states a ha b hb da db fa fb hs)

theorem good_forget {m : Mem} (i project : Nat) (h : Good m) : Good (forget m i project) := by
  have hl : ∀ f : Fact, Later f (if f.id = i && f.project = project then { f with deleted := true } else f) := by
    intro f; split
    · exact ⟨rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, fun e he => ⟨e, he, Int.le_refl _⟩, fun _ => rfl⟩
    · exact Later.same f
  have hfin : ∀ f : Fact, (if f.id = i && f.project = project then { f with deleted := true } else f).fin = f.fin := by
    intro f; split <;> rfl
  have hcl : ∀ f : Fact, (if f.id = i && f.project = project then { f with deleted := true } else f).closedBy = f.closedBy := by
    intro f; split <;> rfl
  refine good_map _ (fun f _ => hl f) h.ids h.dated ?_ ?_ ?_ ?_
  · intro n hn j hj
    obtain ⟨o, ho, h1, h2, h3, h4⟩ := h.links n hn j hj
    exact ⟨o, ho, h1, h2, h3, fun x => endsBy_mono (hl o) (h4 x)⟩
  · intro o ho j hj
    rw [hcl] at hj
    exact h.closers o ho j hj
  · intro a ha b hb da db fa fb hs
    have live : ∀ f : Fact, (if f.id = i && f.project = project then { f with deleted := true } else f).deleted = false →
        f.deleted = false := by
      intro f hf; split at hf
      · simp at hf
      · exact hf
    exact endsBy_mono (hl a) (h.states a ha b hb (live a da) (live b db) fa fb hs)
  · intro f hf
    have := h.windows f hf
    unfold emptyWindow endsBy at this ⊢
    rw [hfin, (hl f).start]; exact this

theorem find_mem {m : Mem} {i : Nat} {f : Fact} (h : find m i = some f) : f ∈ m ∧ f.id = i :=
  ⟨List.mem_of_find?_eq_some h, by simpa using List.find?_some h⟩

theorem targetError_none {m : Mem} {n : Fact} {l : List Nat} (h : targetError m n l = none) :
    ∀ i ∈ l, ∃ o ∈ m, o.id = i ∧ o.deleted = false ∧ o.isFact = true ∧ o.project = n.project ∧ o.start < n.start := by
  induction l with
  | nil => simp
  | cons j l ih =>
    unfold targetError at h
    split at h
    · simp at h
    · rename_i o ho
      split at h
      · simp at h
      · rename_i h1
        split at h
        · simp at h
        · rename_i h2
          split at h
          · simp at h
          · intro i hi
            rcases List.mem_cons.mp hi with rfl | hi
            · obtain ⟨hm, hid⟩ := find_mem ho
              simp at h1
              exact ⟨o, hm, hid, h1.1.1, h1.1.2, h1.2, by omega⟩
            · exact ih h i hi

/-- The shape of an accepted `add`. -/
theorem add_cases (m : Mem) (raw : Fact) :
    (add m raw).1 = m ∨
    (find m raw.id = none ∧ validate m raw.built = none ∧
      ((raw.built.isFact && (isSingle raw.built || !raw.built.replaces.isEmpty)) = true ∧
          (add m raw).1 = sweep (focus raw.built) (m ++ [raw.built]) ∨
       (raw.built.isFact && (isSingle raw.built || !raw.built.replaces.isEmpty)) = false ∧
          (add m raw).1 = m ++ [raw.built])) := by
  unfold add
  simp only
  split
  · exact .inl rfl
  split
  · exact .inl rfl
  · rename_i hf
    have hf' : find m raw.id = none := by
      have : raw.built.id = raw.id := rfl
      rw [this] at hf; simpa using hf
    split
    · exact .inl rfl
    · rename_i hv
      split
      · exact .inl rfl
      · split
        · rename_i hc
          split
          · exact .inl rfl
          · exact .inr ⟨hf', hv, .inl ⟨hc, rfl⟩⟩
        · rename_i hc
          exact .inr ⟨hf', hv, .inr ⟨by simpa using hc, rfl⟩⟩

/-- A validated new fact appended to a good memory: what still has to be closed is closed by `g`. -/
theorem good_append {m : Mem} {n : Fact} (h : Good m) (hid : find m n.id = none) (hv : validate m n = none)
    (hb : n = n.built) (g : Fact → Fact) (hl : ∀ f, Later f (g f)) (hdel : ∀ f, (g f).deleted = f.deleted)
    (hwin : ∀ f, emptyWindow f = false → emptyWindow (g f) = false)
    (hcl : ∀ o ∈ m ++ [n], ∀ i, (g o).closedBy = some i → ∃ x ∈ m ++ [n], x.id = i ∧ o.start < x.start)
    (hrep : ∀ o ∈ m, o.deleted = false → o.isFact = true → n.isFact = true → o.id ∈ n.replaces →
      o.project = n.project → o.start < n.start → endsBy (g o) n.start = true)
    (hst : ∀ a ∈ m ++ [n], ∀ b ∈ m ++ [n], a.deleted = false → b.deleted = false → a.isFact = true → b.isFact = true →
      (a ∈ m → b = n → laterState a b = true → endsBy (g a) b.start = true) ∧
      (a = n → b ∈ m → laterState a b = true → endsBy (g a) b.start = true)) :
    Good ((m ++ [n]).map g) := by
  have hnew : n.legacy = false ∧ n.deleted = false ∧ n.closedBy = none := by rw [hb]; exact ⟨rfl, rfl, rfl⟩
  have hfresh : ∀ o ∈ m, o.id ≠ n.id := fun o ho => by simpa using List.find?_eq_none.mp hid o ho
  unfold validate at hv
  split at hv
  · simp at hv
  · rename_i hwn
    have ht := targetError_none hv
    refine good_map g (fun f _ => hl f) ?_ ?_ ?_ hcl ?_ ?_
    · rw [List.pairwise_append]
      exact ⟨h.ids, List.pairwise_singleton _ _, fun a ha b hb => by simp at hb; rw [hb]; exact hfresh a ha⟩
    · intro f hf
      rcases List.mem_append.mp hf with hf | hf
      · exact h.dated f hf
      · simp at hf; rw [hf]; exact hnew.1
    · intro x hx i hi
      rcases List.mem_append.mp hx with hx | hx
      · obtain ⟨o, ho, h1, h2, h3, h4⟩ := h.links x hx i hi
        exact ⟨o, List.mem_append_left _ ho, h1, h2, h3, fun y => endsBy_mono (hl o) (h4 y)⟩
      · simp at hx; subst hx
        obtain ⟨o, ho, h1, h2, h3, h4, h5⟩ := ht i hi
        exact ⟨o, List.mem_append_left _ ho, h1, h5, h4, fun y => hrep o ho h2 h3 y (h1 ▸ hi) h4 h5⟩
    · intro a ha b hb da db fa fb hs
      rw [hdel] at da db
      have hboth := hst a ha b hb da db fa fb
      rcases List.mem_append.mp ha with ha' | ha' <;> rcases List.mem_append.mp hb with hb' | hb'
      · exact endsBy_mono (hl a) (h.states a ha' b hb' da db fa fb hs)
      · simp at hb'; exact hboth.1 ha' hb' hs
      · simp at ha'; exact hboth.2 ha' hb' hs
      · simp at ha' hb'; subst ha'; subst hb'; simp [laterState] at hs
    · intro f hf
      refine hwin f ?_
      rcases List.mem_append.mp hf with hf | hf
      · exact h.windows f hf
      · simp at hf; subst hf
        simpa using hwn

theorem built_built (f : Fact) : f.built = f.built.built := rfl

theorem good_add {m : Mem} (raw : Fact) (h : Good m) : Good (add m raw).1 := by
  rcases add_cases m raw with h0 | ⟨hid, hv, ⟨hc, h0⟩ | ⟨hc, h0⟩⟩ <;> rw [h0]
  · exact h
  · generalize hn : raw.built = n at *
    have hb : n = n.built := by rw [← hn]; rfl
    have hid' : find m n.id = none := by rw [← hn]; exact hid
    have nd : n.deleted = false := by rw [hb]; rfl
    have nc : n.closedBy = none := by rw [hb]; rfl
    simp only [Bool.and_eq_true] at hc
    have en : eligible (focus n) n = true := by simp [eligible, focus, nd, hc.1]
    have hnm : n ∈ m ++ [n] := by simp
    have hcl0 : ∀ o ∈ m ++ [n], ∀ i, o.closedBy = some i → ∃ x ∈ m ++ [n], x.id = i ∧ o.start < x.start := by
      intro o ho i hi
      rcases List.mem_append.mp ho with ho | ho
      · obtain ⟨x, hx, h1, h2⟩ := h.closers o ho i hi
        exact ⟨x, List.mem_append_left _ hx, h1, h2⟩
      · simp at ho; subst ho; simp [nc] at hi
    rw [sweep_eq]
    refine good_append h hid' hv hb _ (swept_later _ _) (swept_deleted _ _) (swept_window _ _)
      (swept_closer _ _ hcl0) ?_ ?_
    · intro o _ od ofa _ hr hp hlt
      exact swept_closed _ _ o n hnm (by simp [eligible, focus, od, ofa, hp, hr]) en
        (.inl (by simp [replacesLater, hr, hp, hlt]))
    · intro a _ b hbm da db fa fb
      constructor
      · intro _ hbn hs
        subst hbn
        refine swept_closed _ _ a b hbm ?_ en (.inr hs)
        simp [laterState] at hs
        have hsb : isSingle b = true := by have := hs.1.1.1; simpa [isSingle, hs.1.1.2] using this
        simp [eligible, focus, da, fa, hsb, hs.1.1.2, hs.1.2]
      · intro han _ hs
        subst han
        refine swept_closed _ _ a b hbm en ?_ (.inr hs)
        simp [laterState] at hs
        simp [eligible, focus, db, fb, hs.1.1.1, hs.1.1.2, hs.1.2]
  · generalize hn : raw.built = n at *
    have hb : n = n.built := by rw [← hn]; rfl
    have hid' : find m n.id = none := by rw [← hn]; exact hid
    have nc : n.closedBy = none := by rw [hb]; rfl
    have := good_append h hid' hv hb id Later.same (fun _ => rfl) (fun _ x => x) ?_ ?_ ?_
    · simpa using this
    · intro o ho i hi
      rcases List.mem_append.mp ho with ho | ho
      · obtain ⟨x, hx, h1, h2⟩ := h.closers o ho i hi
        exact ⟨x, List.mem_append_left _ hx, h1, h2⟩
      · simp at ho; subst ho; simp [nc] at hi
    · intro o _ _ _ nf hr _ _
      simp [nf] at hc
      rw [hc.2] at hr; simp at hr
    · intro a _ b _ _ _ fa fb
      constructor
      · intro _ hbn hs
        subst hbn
        simp [laterState] at hs
        simp [fb, isSingle, hs.1.1.2] at hc
        simp [isSingle] at hs
        rw [hc.1] at hs; simp at hs
      · intro han _ hs
        subst han
        simp [laterState] at hs
        simp [fa, hs.1.1.1] at hc

/-- The writes of the model. `sweepAll` is the supersession sweep of `memory_consolidate`. -/
inductive Write where
  | add (f : Fact)
  | forget (id project : Nat)
  | sweepAll
deriving Repr

def step (m : Mem) : Write → Mem
  | .add f => (add m f).1
  | .forget i p => forget m i p
  | .sweepAll => sweep (fun _ => true) m

def after (m : Mem) (ws : List Write) : Mem := ws.foldl step m

theorem good_step {m : Mem} (w : Write) (h : Good m) : Good (step m w) := by
  cases w with
  | add f => exact good_add f h
  | forget i p => exact good_forget i p h
  | sweepAll => exact good_sweep _ h

/-- Every memory built by the engine satisfies the invariants. -/
theorem reachable_is_good (ws : List Write) : Good (after [] ws) := by
  have : ∀ m, Good m → Good (after m ws) := by
    induction ws with
    | nil => exact fun m h => h
    | cons w ws ih => exact fun m h => ih _ (good_step w h)
  exact this [] good_empty

/-! ### Public theorems -/

theorem step_later (m : Mem) (w : Write) : ∀ f ∈ m, ∃ g ∈ step m w, Later f g := by
  intro f hf
  cases w with
  | forget i p =>
    refine ⟨_, List.mem_map.mpr ⟨f, hf, rfl⟩, ?_⟩
    split
    · exact ⟨rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, fun e he => ⟨e, he, Int.le_refl _⟩, fun _ => rfl⟩
    · exact Later.same f
  | sweepAll => exact ⟨_, List.mem_map.mpr ⟨f, hf, rfl⟩, swept_later _ _ f⟩
  | add raw =>
    simp only [step]
    rcases add_cases m raw with h0 | ⟨_, _, ⟨_, h0⟩ | ⟨_, h0⟩⟩ <;> rw [h0]
    · exact ⟨f, hf, Later.same f⟩
    · exact ⟨_, List.mem_map.mpr ⟨f, List.mem_append_left _ hf, rfl⟩, swept_later _ _ f⟩
    · exact ⟨f, List.mem_append_left _ hf, Later.same f⟩

/-- Ends are never reopened: whatever is written later, a fact stays, keeps its start, its text and its identity, its
end can only move earlier (never later, never removed), and a forgotten fact stays forgotten. -/
theorem ends_never_reopen (m : Mem) (ws : List Write) : ∀ f ∈ m, ∃ g ∈ after m ws, Later f g := by
  induction ws generalizing m with
  | nil => exact fun f hf => ⟨f, hf, Later.same f⟩
  | cons w ws ih =>
    intro f hf
    obtain ⟨g, hg, h1⟩ := step_later m w f hf
    obtain ⟨h, hh, h2⟩ := ih (step m w) g hg
    exact ⟨h, hh, h1.trans h2⟩

/-- `x` is replaced or closed by `y`. -/
def Edge (m : Mem) (x y : Nat) : Prop :=
  ∃ a ∈ m, ∃ b ∈ m, a.id = x ∧ b.id = y ∧ (x ∈ b.replaces ∨ a.closedBy = some y)

theorem unique_id {m : Mem} (h : m.Pairwise (fun a b => a.id ≠ b.id)) {a b : Fact} (ha : a ∈ m) (hb : b ∈ m)
    (e : a.id = b.id) : a = b := by
  induction m with
  | nil => simp at ha
  | cons c m ih =>
    obtain ⟨h1, h2⟩ := List.pairwise_cons.mp h
    rcases List.mem_cons.mp ha with ha | ha <;> rcases List.mem_cons.mp hb with hb | hb
    · rw [ha, hb]
    · exact absurd (ha ▸ e) (h1 b hb)
    · exact absurd (hb ▸ e.symm) (h1 a ha)
    · exact ih h2 ha hb

/-- No cycle: following "replaced by" or "closed by" links, of any length, never comes back to the same fact. -/
theorem no_replacement_cycle (ws : List Write) (x : Nat) : ¬ Relation.TransGen (Edge (after [] ws)) x x := by
  have g := reachable_is_good ws
  generalize after [] ws = m at g
  have edge : ∀ x y, Edge m x y → ∀ a ∈ m, ∀ b ∈ m, a.id = x → b.id = y → a.start < b.start := by
    rintro x y ⟨a, ha, b, hb, hx, hy, hr⟩ a' ha' b' hb' hx' hy'
    have ea := unique_id g.ids ha' ha (hx'.trans hx.symm)
    have eb := unique_id g.ids hb' hb (hy'.trans hy.symm)
    subst ea; subst eb
    rcases hr with hr | hr
    · obtain ⟨o, ho, h1, h2, _⟩ := g.links b' hb x hr
      have := unique_id g.ids ho ha (h1.trans hx.symm)
      rw [← this]; exact h2
    · obtain ⟨n, hn, h1, h2⟩ := g.closers a' ha y hr
      have := unique_id g.ids hn hb (h1.trans hy.symm)
      rw [← this]; exact h2
  have mem : ∀ x y, Edge m x y → ∃ b ∈ m, b.id = y := fun x y ⟨_, _, b, hb, _, hy, _⟩ => ⟨b, hb, hy⟩
  have path : ∀ y, Relation.TransGen (Edge m) x y → ∀ a ∈ m, ∀ b ∈ m, a.id = x → b.id = y → a.start < b.start := by
    intro y h
    induction h with
    | single e => exact edge _ _ e
    | tail h e ih =>
      intro a ha b hb hx hy
      obtain ⟨c, hc, hce⟩ : ∃ c ∈ m, c.id = _ := by
        obtain ⟨c, hc, _, _, hce, _⟩ := e
        exact ⟨c, hc, hce⟩
      exact Int.lt_trans (ih a ha c hc hx hce) (edge _ _ e c hc b hb hce hy)
  intro h
  have hx : ∃ a ∈ m, a.id = x := by
    cases h with
    | single e => obtain ⟨a, ha, _, _, hx, _⟩ := e; exact ⟨a, ha, hx⟩
    | tail _ e => exact mem _ _ e
  obtain ⟨a, ha, hax⟩ := hx
  exact Int.lt_irrefl _ (path x h a ha a ha hax hax)

/-- Disjoint windows: two live facts of one project and one single-valued identity, with DIFFERENT starts, are never
valid at the same instant. Equal starts are excluded on purpose: see `equal_starts_coexist`. -/
theorem single_states_are_disjoint (ws : List Write) (a b : Fact) (ha : a ∈ after [] ws) (hb : b ∈ after [] ws)
    (da : a.deleted = false) (db : b.deleted = false) (fa : a.isFact = true) (fb : b.isFact = true)
    (sa : isSingle a = true) (hi : b.ident = a.ident) (hp : b.project = a.project) (hne : a.start ≠ b.start) (t : Int) :
    ¬ (validAt a t = true ∧ validAt b t = true) := by
  have g := reachable_is_good ws
  have key : ∀ a ∈ after [] ws, ∀ b ∈ after [] ws, a.deleted = false → b.deleted = false → a.isFact = true →
      b.isFact = true → isSingle a = true → b.ident = a.ident → b.project = a.project → a.start < b.start →
      ¬ (validAt a t = true ∧ validAt b t = true) := by
    intro a ha b hb da db fa fb sa hi hp hlt ⟨va, vb⟩
    have he := g.states a ha b hb da db fa fb (by simp [laterState, sa, hi, hp, hlt])
    obtain ⟨e, h1, h2⟩ := (endsBy_iff _ _).mp he
    have hd := g.dated b hb
    simp [validAt, endsBy, h1] at va
    simp [validAt, hd] at vb
    omega
  rcases Int.lt_or_gt_of_ne hne with h | h
  · exact key a ha b hb da db fa fb sa hi hp h
  · have sb : isSingle b = true := by simpa [isSingle, hi] using sa
    exact fun ⟨x, y⟩ => key b hb a ha db da fb fa sb hi.symm hp.symm h ⟨y, x⟩

/-- The view at a date depends on the stored records only, not on the order in which they are stored. -/
theorem view_ignores_storage_order {m m' : Mem} (h : m.Perm m') (project : Nat) (t : Int) :
    (view m project t).Perm (view m' project t) := (h.filter _).map _

/-- At any date, the facts a view shows for one single-valued identity all begin at the same instant. -/
theorem view_shows_one_state (ws : List Write) (project : Nat) (t : Int) (a b : Fact) (ha : a ∈ after [] ws)
    (hb : b ∈ after [] ws) (va : shown project t a = true) (vb : shown project t b = true) (fa : a.isFact = true)
    (fb : b.isFact = true) (sa : isSingle a = true) (hi : b.ident = a.ident) : a.start = b.start := by
  simp only [shown, Bool.and_eq_true, Bool.not_eq_true', decide_eq_true_eq] at va vb
  by_cases h : a.start = b.start
  · exact h
  · exact absurd ⟨va.2, vb.2⟩ (single_states_are_disjoint ws a b ha hb va.1.1 vb.1.1 fa fb sa hi
      (vb.1.2.trans va.1.2.symm) h t)

/-- On a memory the engine built, a sweep finds nothing to do: `add` has already closed everything. -/
theorem sweep_finds_nothing {m : Mem} (g : Good m) (p : Fact → Bool) : sweep p m = m ∧ impacts p m = [] := by
  have done : ∀ f ∈ m, eligible p f = true → ∀ n, successor (m.filter (eligible p)) f = some n →
      endsBy f n.start = true := by
    intro f hf ef n hn
    obtain ⟨hm, hlt, hp, hor⟩ := successor_spec hn
    obtain ⟨hnm, en⟩ := List.mem_filter.mp hm
    simp [eligible] at ef en
    rcases hor with hr | ⟨hs, hi⟩
    · obtain ⟨o, ho, h1, _, _, h4⟩ := g.links n hnm f.id (by simpa using hr)
      rw [← unique_id g.ids ho hf h1]; exact h4 en.1.2
    · exact g.states f hf n hnm ef.1.1 en.1.1 ef.1.2 en.1.2 (by simp [laterState, hs, hi, hp, hlt])
  constructor
  · have : ∀ f ∈ m, swept p m f = f := by
      intro f hf
      unfold swept
      split
      · rename_i ef
        cases hs : successor (m.filter (eligible p)) f with
        | none => rfl
        | some n => simp [closeWith, done f hf ef n hs]
      · rfl
    rw [sweep_eq]
    exact (List.map_congr_left this).trans (List.map_id' m)
  · unfold impacts
    rw [List.filterMap_eq_nil_iff]
    intro f hf
    obtain ⟨hm, ef⟩ := List.mem_filter.mp hf
    split
    · rfl
    · rename_i n hn
      simp [done f hm ef n hn]

/-- The supersession sweep of `memory_consolidate` changes nothing on a memory written by the engine. -/
theorem consolidation_sweep_is_idle (ws : List Write) : sweep (fun _ => true) (after [] ws) = after [] ws :=
  (sweep_finds_nothing (reachable_is_good ws) _).1

/-- What a sweep does to one fact: nothing, or it closes it at the start of its successor, earlier than before. -/
theorem swept_cases (p : Fact → Bool) (m : Mem) (f : Fact) : swept p m f = f ∨
    ∃ x ∈ m, eligible p f = true ∧ eligible p x = true ∧ f.start < x.start ∧ x.project = f.project ∧
      (x.replaces.contains f.id = true ∨ (isSingle f = true ∧ x.ident = f.ident)) ∧
      endsBy f x.start = false ∧ (swept p m f).fin = some x.start := by
  unfold swept
  split
  · rename_i ef
    cases hs : successor (m.filter (eligible p)) f with
    | none => exact .inl rfl
    | some x =>
      obtain ⟨hm, hlt, hp, hor⟩ := successor_spec hs
      obtain ⟨hxm, ex⟩ := List.mem_filter.mp hm
      simp only [closeWith]
      split
      · exact .inl rfl
      · rename_i he
        exact .inr ⟨x, hxm, ef, ex, hlt, hp, hor, by simpa using he, rfl⟩
  · exact .inl rfl

/-- In a good memory an existing successor has already closed what it succeeds. -/
theorem already_closed {m : Mem} (g : Good m) {f x : Fact} (hf : f ∈ m) (hx : x ∈ m) {p : Fact → Bool}
    (ef : eligible p f = true) (ex : eligible p x = true) (hlt : f.start < x.start) (hp : x.project = f.project)
    (hor : x.replaces.contains f.id = true ∨ (isSingle f = true ∧ x.ident = f.ident)) : endsBy f x.start = true := by
  simp [eligible] at ef ex
  rcases hor with hr | ⟨hs, hi⟩
  · obtain ⟨o, ho, h1, _, _, h4⟩ := g.links x hx f.id (by simpa using hr)
    rw [← unique_id g.ids ho hf h1]; exact h4 ex.1.2
  · exact g.states f hf x hx ef.1.1 ex.1.1 ef.1.2 ex.1.2 (by simp [laterState, hs, hi, hp, hlt])

/-- The past is stable: adding a fact that begins at `s` changes no view at a date before `s`. -/
theorem past_views_are_stable (ws : List Write) (raw : Fact) (project : Nat) (t : Int) (ht : t < raw.start) :
    view (add (after [] ws) raw).1 project t = view (after [] ws) project t := by
  have g := reachable_is_good ws
  generalize after [] ws = m at g
  have hstart : raw.built.start = raw.start := rfl
  have hleg : raw.built.legacy = false := rfl
  have hnew : shown project t raw.built = false := by
    have : ¬ raw.built.start ≤ t := by omega
    simp [shown, validAt, this, hleg]
  rcases add_cases m raw with h0 | ⟨_, _, ⟨_, h0⟩ | ⟨_, h0⟩⟩ <;> rw [h0]
  · have same : ∀ f ∈ m ++ [raw.built],
        shown project t (swept (focus raw.built) (m ++ [raw.built]) f) = shown project t f := by
      intro f hf
      have l := swept_later (focus raw.built) (m ++ [raw.built]) f
      have ld := swept_deleted (focus raw.built) (m ++ [raw.built]) f
      rcases swept_cases (focus raw.built) (m ++ [raw.built]) f with h1 | ⟨x, hx, ef, ex, hlt, hp, hor, hno, hfin⟩
      · rw [h1]
      · rcases List.mem_append.mp hf with hfm | hfn
        · rcases List.mem_append.mp hx with hxm | hxn
          · rw [already_closed g hfm hxm ef ex hlt hp hor] at hno
            simp at hno
          · simp at hxn
            have hx' : t < x.start := by rw [hxn]; omega
            have e1 : endsBy (swept (focus raw.built) (m ++ [raw.built]) f) t = false := by
              simp [endsBy, hfin]; omega
            have e2 : endsBy f t = false := by
              cases he : endsBy f t with
              | false => rfl
              | true =>
                obtain ⟨e, he1, he2⟩ := (endsBy_iff f t).mp he
                have := (endsBy_iff f x.start).mpr ⟨e, he1, by omega⟩
                rw [this] at hno; simp at hno
            simp [shown, validAt, e1, e2, ld, l.project, l.legacy, l.start]
        · simp at hfn
          have : ¬ f.start ≤ t := by rw [hfn]; omega
          have hl : f.legacy = false := by rw [hfn]; exact hleg
          simp [shown, validAt, ld, l.project, l.legacy, l.start, this, hl]
    have : ∀ l : List Fact, (∀ f ∈ l, shown project t (swept (focus raw.built) (m ++ [raw.built]) f) = shown project t f) →
        ((l.map (swept (focus raw.built) (m ++ [raw.built]))).filter (shown project t)).map (·.id) =
          (l.filter (shown project t)).map (·.id) := by
      intro l
      induction l with
      | nil => intro _; rfl
      | cons a l ih =>
        intro h
        have ha := h a List.mem_cons_self
        have hr := ih (fun f hf => h f (List.mem_cons_of_mem _ hf))
        simp only [List.map_cons, List.filter_cons, ha]
        split
        · simp only [List.map_cons, hr, (swept_later (focus raw.built) (m ++ [raw.built]) a).id]
        · exact hr
    have h2 := this (m ++ [raw.built]) same
    rw [sweep_eq]
    simp only [view, h2, List.filter_append, hnew, List.filter_cons, List.filter_nil]
    simp
  · simp [view, List.filter_append, hnew]

/-- Forgetting a fact only removes it from the views: it reopens nothing. -/
theorem forget_only_removes (m : Mem) (i project : Nat) (t : Int) :
    view (forget m i project) project t = (view m project t).filter (fun j => j ≠ i) := by
  have one : ∀ f : Fact, shown project t (if f.id = i && f.project = project then { f with deleted := true } else f) =
      (shown project t f && decide (f.id ≠ i)) := by
    intro f
    by_cases h1 : f.id = i <;> by_cases h2 : f.project = project <;> simp [shown, h1, h2]
  have ids : ∀ f : Fact, (if f.id = i && f.project = project then { f with deleted := true } else f).id = f.id := by
    intro f; split <;> rfl
  unfold view forget
  induction m with
  | nil => rfl
  | cons a m ih =>
    simp only [List.map_cons, List.filter_cons, one]
    by_cases h1 : a.id = i <;> cases h4 : shown project t a <;>
      simp [h1] at ih ⊢ <;> first | exact ih | (simp only [ids]; simp [h1, ih])

/-- No window is empty (4.5.0): every fact written by the modelled writes from an empty memory, of any kind, is valid at
its own start, closings included. A store written by 4.4.1 may hold empty windows. -/
theorem windows_are_not_empty (ws : List Write) (f : Fact) (hf : f ∈ after [] ws) : validAt f f.start = true := by
  have g := reachable_is_good ws
  have := g.windows f hf
  unfold emptyWindow at this
  simp [validAt, this]

/-! ### Witnesses: the hypotheses are satisfiable, and the limits are real -/
namespace Example

def owner : Ident := { subject := 1, predicate := 1, single := true }
def fact (id : Nat) (start : Int) (ident : Option Ident := none) (replaces : List Nat := []) (fin : Option Int := none) : Fact :=
  { id, project := 1, isFact := true, text := id, start, legacy := false, fin, closedBy := none, ident, replaces,
    deleted := false, created := id }

/-- Three states of one identity, written out of order, then an explicit replacement. -/
def history : List Write :=
  [.add (fact 1 10 (some owner)), .add (fact 2 30 (some owner)), .add (fact 3 20 (some owner)), .add (fact 4 40 none [2])]

theorem witness_windows : (after [] history).map (fun f => (f.id, f.start, f.fin, f.closedBy)) =
    [(1, 10, some 20, some 3), (2, 30, some 40, some 4), (3, 20, some 30, some 2), (4, 40, none, none)] := by decide

theorem witness_views : view (after [] history) 1 15 = [1] ∧ view (after [] history) 1 20 = [3] ∧
    view (after [] history) 1 39 = [2] ∧ view (after [] history) 1 40 = [4] := by decide

def a1 : Fact := { fact 1 10 (some owner) with fin := some 20, closedBy := some 3 }
def a3 : Fact := { fact 3 20 (some owner) with fin := some 30, closedBy := some 2 }

/-- `single_states_are_disjoint` applied to facts 1 and 3 of this history, at every instant. -/
theorem witness_disjoint (t : Int) : a1 ∈ after [] history ∧ a3 ∈ after [] history ∧
    ¬ (validAt a1 t = true ∧ validAt a3 t = true) :=
  ⟨by decide, by decide,
   single_states_are_disjoint history a1 a3 (by decide) (by decide) rfl rfl rfl rfl rfl rfl rfl (by decide) t⟩

/-- `past_views_are_stable` on a write that does close a fact: the present changes, the past does not. -/
theorem witness_past :
    view (add (after [] history) (fact 5 35 (some owner))).1 1 34 = view (after [] history) 1 34 ∧
    view (add (after [] history) (fact 5 35 (some owner))).1 1 36 ≠ view (after [] history) 1 36 :=
  ⟨past_views_are_stable history (fact 5 35 (some owner)) 1 34 (by decide), by decide⟩

/-- The edges of the acyclicity theorem are not an empty relation. -/
theorem witness_edge : Edge (after [] history) 2 4 ∧ Edge (after [] history) 1 3 := by
  refine ⟨⟨_, .tail _ (.head _), _, .tail _ (.tail _ (.tail _ (.head _))), rfl, rfl, .inl (by decide)⟩,
    ⟨_, .head _, _, .tail _ (.tail _ (.head _)), rfl, rfl, .inr rfl⟩⟩

/-- Refused: a replacement that does not begin strictly later, or whose target has already ended. -/
theorem witness_refusals :
    (add (after [] history) (fact 9 10 none [1])).2 = .refused .notLater ∧
    (add (after [] history) (fact 9 50 none [1])).2 = .refused .targetEnded ∧
    (add (after [] history) (fact 9 50 none [7])).2 = .refused .badTarget ∧
    (add (after [] history) (fact 9 50 (some owner) [] (some 50))).2 = .refused .emptyWindow := by decide

/-- LIMIT (kept as it is): two states of one identity with the SAME start are both valid. -/
theorem equal_starts_coexist :
    view (after [] [.add (fact 1 10 (some owner)), .add (fact 2 10 (some owner))]) 1 12 = [1, 2] := by decide

/-- 4.5.0: an ordinary fact whose end does not follow its start is refused, before its id is even looked at. -/
theorem empty_window_refused :
    (add [] (fact 1 10 none [] (some 5))).2 = .refused .emptyWindow ∧ (add [] (fact 1 10 none [] (some 10))).1 = [] ∧
    (add (after [] history) (fact 1 10 none [] (some 10))).2 = .refused .emptyWindow := by decide

/-- LIMIT: forgetting the successor leaves a hole; the closed fact is not reopened and still names its closer. -/
theorem forgetting_the_successor_leaves_a_hole :
    let m := after [] [.add (fact 1 10 (some owner)), .add (fact 2 20 (some owner)), .forget 2 1]
    view m 1 15 = [1] ∧ view m 1 25 = [] ∧ m.map (·.closedBy) = [some 2, none] := by decide

end Example
end MemoryOS.Temporal
