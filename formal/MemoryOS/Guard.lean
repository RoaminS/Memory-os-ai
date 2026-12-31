/-
4.5.0, Lot 8. The secret guard: the walk, the scan loop and the refusal, over SIMPLIFIED patterns.

Models the structure of `secret_guard.Guard` (`Rule.first`, `_strings`, `findings`, `check`) and the NUL-free view of
`_views`. What a rule recognizes is NOT modelled: a rule is any function that, at a position, finds nothing or one
candidate (end of its label, end of its match, accepted or not). `Toy` and `Overlap` give such rules in full: simplified
pattern semantics, not the catalog. The real regular expressions, the real second scans (`_assignments`, `_bearers`,
`_elided_keys`) and the decoded views (URL and JSON escapes) stay outside every proof; the guard's own tests cover them.

Two resumptions after a REJECTED candidate: `afterMatch` is `re.finditer` (the v1 floor, kept by every v2 rule),
`afterLabel` restarts just after the label (the second scan of a v2 rule, `Rule.resumes`). In the product one rule,
`url_credentials`, also changed its ACCEPTANCE in v2: that change is outside this model, whose v2 rules keep their v1
`look`. Nothing here proves that a scan runs in linear time: `attempts_are_linear` counts attempts, not their cost.
-/
namespace MemoryOS.Guard

/-- Characters are codes; 0 is NUL. -/
abbrev Text := List Nat

structure Candidate where
  labelEnd : Nat
  stop : Nat
  accepted : Bool
deriving DecidableEq, Repr

structure Rule where
  id : Nat
  look : Text → Nat → Option Candidate
  /-- A label has at least one character, and the match covers the label. -/
  progress : ∀ t p c, look t p = some c → p < c.labelEnd ∧ c.labelEnd ≤ c.stop
  /-- Catalog v2 (4.5.0): besides its v1 scan (`re.finditer`, the floor), the rule has a second scan that resumes after
  each label (`Rule.scan`: `_assignments`, `_bearers`). Its findings are ADDED to those of the floor. -/
  resumes : Bool := false

inductive Resume where | afterMatch | afterLabel
deriving DecidableEq, Repr

def Resume.next : Resume → Candidate → Nat
  | .afterMatch, c => c.stop
  | .afterLabel, c => c.labelEnd

structure Outcome where
  /-- Start of the first accepted candidate. -/
  hit : Option Nat
  /-- Number of attempts (positions at which the rule was tried). -/
  attempts : Nat
deriving DecidableEq, Repr

/-- The scan loop from position `p`; `fuel` bounds the recursion (`scan` gives one unit per position). -/
def scanFrom (mode : Resume) (r : Rule) (t : Text) : Nat → Nat → Outcome
  | 0, _ => { hit := none, attempts := 0 }
  | fuel + 1, p =>
    if t.length < p then { hit := none, attempts := 0 }
    else match r.look t p with
      | none => let o := scanFrom mode r t fuel (p + 1); { o with attempts := o.attempts + 1 }
      | some c =>
        if c.accepted then { hit := some p, attempts := 1 }
        else let o := scanFrom mode r t fuel (mode.next c); { o with attempts := o.attempts + 1 }

def scan (mode : Resume) (r : Rule) (t : Text) : Outcome := scanFrom mode r t (t.length + 1) 0

def accepts (r : Rule) (t : Text) (p : Nat) : Bool := ((r.look t p).map (·.accepted)).getD false

/-! ### The scan loop -/

theorem next_gt (mode : Resume) (r : Rule) (t : Text) (p : Nat) (c : Candidate) (h : r.look t p = some c) :
    p < mode.next c := by
  have := r.progress t p c h
  cases mode <;> simp [Resume.next] <;> omega

theorem attempts_from (mode : Resume) (r : Rule) (t : Text) (fuel p : Nat) :
    (scanFrom mode r t fuel p).attempts ≤ t.length + 1 - p := by
  induction fuel generalizing p with
  | zero => simp [scanFrom]
  | succ fuel ih =>
    unfold scanFrom
    split
    · simp
    · split
      · have := ih (p + 1); simp only; omega
      · rename_i c hc
        split
        · simp only; omega
        · have := ih (mode.next c)
          have := next_gt mode r t p c hc
          simp only; omega

/-- Linear number of attempts, in both modes: at most one per position, plus one at the end of the text. The cost of
ONE attempt is the regular expression's, not bounded here: see `total_cost_is_linear`. -/
theorem attempts_are_linear (mode : Resume) (r : Rule) (t : Text) : (scan mode r t).attempts ≤ t.length + 1 := by
  simpa [scan] using attempts_from mode r t (t.length + 1) 0

/-- Total cost, for a cost function `cost` of one attempt at a position. -/
def costFrom (cost : Nat → Nat) (mode : Resume) (r : Rule) (t : Text) : Nat → Nat → Nat
  | 0, _ => 0
  | fuel + 1, p =>
    if t.length < p then 0
    else cost p + match r.look t p with
      | none => costFrom cost mode r t fuel (p + 1)
      | some c => if c.accepted then 0 else costFrom cost mode r t fuel (mode.next c)

theorem cost_le (cost : Nat → Nat) (k : Nat) (hk : ∀ p, cost p ≤ k) (mode : Resume) (r : Rule) (t : Text) (fuel p : Nat) :
    costFrom cost mode r t fuel p ≤ k * (scanFrom mode r t fuel p).attempts := by
  induction fuel generalizing p with
  | zero => simp [costFrom]
  | succ fuel ih =>
    unfold costFrom scanFrom
    have h0 := hk p
    split
    · simp
    · split
      · have := ih (p + 1); simp only [Nat.mul_add, Nat.mul_one]; omega
      · split
        · simp only [Nat.mul_one]; omega
        · rename_i c _ _
          have := ih (mode.next c); simp only [Nat.mul_add, Nat.mul_one]; omega

/-- The whole scan is linear IF one attempt costs at most `k`. An attempt that reads an unbounded value does not
satisfy the hypothesis, and resuming inside that value can then cost a quadratic time. -/
theorem total_cost_is_linear (cost : Nat → Nat) (k : Nat) (hk : ∀ p, cost p ≤ k) (mode : Resume) (r : Rule) (t : Text) :
    costFrom cost mode r t (t.length + 1) 0 ≤ k * (t.length + 1) :=
  Nat.le_trans (cost_le cost k hk mode r t _ _) (Nat.mul_le_mul_left k (attempts_are_linear mode r t))

theorem hit_from (mode : Resume) (r : Rule) (t : Text) (fuel p q : Nat) (h : (scanFrom mode r t fuel p).hit = some q) :
    accepts r t q = true := by
  induction fuel generalizing p with
  | zero => simp [scanFrom] at h
  | succ fuel ih =>
    unfold scanFrom at h
    split at h
    · simp at h
    · split at h
      · exact ih _ h
      · rename_i c hc
        split at h
        · rename_i ha
          simp at h; subst h
          simp [accepts, hc, ha]
        · exact ih _ h

/-- A finding is real: the rule accepts a candidate at the reported position. -/
theorem hit_is_accepted (mode : Resume) (r : Rule) (t : Text) (q : Nat) (h : (scan mode r t).hit = some q) :
    accepts r t q = true := hit_from mode r t _ _ q h

theorem miss_from (r : Rule) (t : Text) (fuel p : Nat) (hf : t.length + 1 ≤ fuel + p)
    (h : (scanFrom .afterLabel r t fuel p).hit = none) (q : Nat) (hp : p ≤ q) (hq : q ≤ t.length)
    (ha : accepts r t q = true) :
    ∃ o c, r.look t o = some c ∧ c.accepted = false ∧ o < q ∧ q < c.labelEnd := by
  induction fuel generalizing p with
  | zero => omega
  | succ fuel ih =>
    unfold scanFrom at h
    split at h
    · omega
    · split at h
      · rename_i hn
        have hne : p ≠ q := by intro e; subst e; simp [accepts, hn] at ha
        exact ih (p + 1) (by omega) h (by omega)
      · rename_i c hc
        split at h
        · simp at h
        · rename_i hr
          have hne : p ≠ q := by intro e; subst e; simp [accepts, hc] at ha; exact hr ha
          by_cases hin : q < c.labelEnd
          · exact ⟨p, c, hc, by simpa using hr, by omega, hin⟩
          · have := (r.progress t p c hc).1
            exact ih c.labelEnd (by omega) h (by omega)

/-- Resuming after the label misses nothing, except a candidate that begins INSIDE the label of a rejected one. -/
theorem after_label_misses_only_inside_labels (r : Rule) (t : Text) (h : (scan .afterLabel r t).hit = none)
    (q : Nat) (hq : q ≤ t.length) (ha : accepts r t q = true) :
    ∃ o c, r.look t o = some c ∧ c.accepted = false ∧ o < q ∧ q < c.labelEnd :=
  miss_from r t (t.length + 1) 0 (by omega) h q (by omega) hq ha

/-- No candidate begins inside the label of another one (true of a rule whose labels do not overlap themselves). -/
def LabelsApart (r : Rule) : Prop :=
  ∀ t o c, r.look t o = some c → ∀ q, o < q → q < c.labelEnd → r.look t q = none

/-- With such labels, a text the scan lets through holds no accepted candidate at all. -/
theorem accepted_text_has_no_secret (r : Rule) (hr : LabelsApart r) (t : Text)
    (h : (scan .afterLabel r t).hit = none) : ∀ q, q ≤ t.length → accepts r t q = false := by
  intro q hq
  cases ha : accepts r t q with
  | false => rfl
  | true =>
    obtain ⟨o, c, h1, _, h3, h4⟩ := after_label_misses_only_inside_labels r t h q hq ha
    simp [accepts, hr t o c h1 q h3 h4] at ha

/-! ### The walk of the arguments -/

inductive Part where
  /-- A declared field name, by code. -/
  | field (n : Nat)
  | index (i : Nat)
  /-- A free dictionary key or its value: shown `<key>`, never the key. -/
  | key
deriving DecidableEq, Repr

mutual
inductive Tree where
  | text (s : Text)
  /-- Numbers, booleans, null: not scanned. -/
  | other
  /-- A value whose reading raises. -/
  | broken
  | node (children : Forest)
inductive Forest where
  | nil
  | cons (p : Part) (t : Tree) (rest : Forest)
end

inductive Event where
  | str (path : List Part) (s : Text)
  /-- The scan cannot go on: `ScanLimit` (a container deeper than `max_depth`) or any other exception. -/
  | error
deriving DecidableEq, Repr

mutual
def walk (maxDepth : Nat) (depth : Nat) (path : List Part) : Tree → List Event
  | .text s => [.str path s]
  | .other => []
  | .broken => [.error]
  | .node cs => if maxDepth ≤ depth then [.error] else walkAll maxDepth (depth + 1) path cs
def walkAll (maxDepth : Nat) (depth : Nat) (path : List Part) : Forest → List Event
  | .nil => []
  | .cons p t rest => walk maxDepth depth (path ++ [p]) t ++ walkAll maxDepth depth path rest
end

/-- `_views`: the text, and its NUL-free view when it holds NUL characters. -/
def views (s : Text) : List Text := if s.contains 0 then [s, s.filter (· ≠ 0)] else [s]

structure Catalog where
  rules : List Rule
  maxDepth : Nat
  maxFindings : Nat

/-- `Rule.first`: the floor's scan, and the second scan of a v2 rule. -/
def Rule.fires (r : Rule) (v : Text) : Bool :=
  (scan .afterMatch r v).hit.isSome || (r.resumes && (scan .afterLabel r v).hit.isSome)

def fires (c : Catalog) (v : Text) : List Nat := (c.rules.filter (·.fires v)).map (·.id)

/-- The rule ids found in one string, over its views, in order. -/
def ruleIds (c : Catalog) (s : Text) : List Nat := (views s).flatMap (fires c)

structure Finding where
  path : List Part
  rule : Nat
deriving DecidableEq, Repr

/-- The answer. It has NO field able to hold a text: only paths of declared names and indices, and rule ids. -/
inductive Verdict where
  | clean
  | detected (found : List Finding) (truncated : Bool)
  | failed
deriving DecidableEq, Repr

/-- Adds the findings of one string; `true`: the limit was hit, stop. -/
def note (limit : Nat) (path : List Part) : List Nat → List Finding → List Finding × Bool
  | [], acc => (acc, false)
  | i :: is, acc =>
    if { path, rule := i } ∈ acc then note limit path is acc
    else if limit ≤ acc.length then (acc, true)
    else note limit path is (acc ++ [{ path, rule := i }])

def collect (c : Catalog) : List Event → List Finding → Verdict
  | [], acc => if acc.isEmpty then .clean else .detected acc false
  | .error :: _, _ => .failed
  | .str path s :: es, acc =>
    match note c.maxFindings path (ruleIds c s) acc with
    | (acc', true) => .detected acc' true
    | (acc', false) => collect c es acc'

/-- `Guard.check`, before any write. -/
def check (c : Catalog) (t : Tree) : Verdict := collect c (walk c.maxDepth 0 [] t) []

/-- A guarded write: the store is touched only when the verdict is `clean`. -/
def guardedWrite {S : Type} (c : Catalog) (t : Tree) (write : S → S) (s : S) : S × Verdict :=
  match check c t with
  | .clean => (write s, .clean)
  | v => (s, v)

/-! ### Public theorems on the walk -/

theorem note_keeps (limit : Nat) (path : List Part) (is : List Nat) (acc : List Finding) :
    acc.length ≤ (note limit path is acc).1.length := by
  induction is generalizing acc with
  | nil => simp [note]
  | cons i is ih =>
    unfold note
    split
    · exact ih acc
    · split
      · simp
      · have := ih (acc ++ [{ path, rule := i }]); simp at this; omega

theorem note_clean (limit : Nat) (path : List Part) (is : List Nat) (h : note limit path is [] = ([], false)) :
    is = [] := by
  cases is with
  | nil => rfl
  | cons i is =>
    unfold note at h
    simp only [List.not_mem_nil, ite_false, List.nil_append, List.length_nil] at h
    split at h
    · simp at h
    · have := note_keeps limit path is [{ path, rule := i }]
      rw [h] at this; simp at this

theorem collect_clean (c : Catalog) (es : List Event) (acc : List Finding) (h : collect c es acc = .clean) :
    acc = [] ∧ ∀ e ∈ es, ∃ path s, e = .str path s ∧ ruleIds c s = [] := by
  induction es generalizing acc with
  | nil =>
    unfold collect at h
    split at h
    · rename_i he; exact ⟨by simpa using he, by simp⟩
    · simp at h
  | cons e es ih =>
    cases e with
    | error => simp [collect] at h
    | str path s =>
      unfold collect at h
      split at h
      · simp at h
      · rename_i acc' hn
        obtain ⟨h1, h2⟩ := ih acc' h
        have hk := note_keeps c.maxFindings path (ruleIds c s) acc
        rw [hn, h1] at hk
        have h0 : acc = [] := by simpa using hk
        subst h0; subst h1
        refine ⟨rfl, ?_⟩
        intro e he
        rcases List.mem_cons.mp he with rfl | he
        · exact ⟨path, s, rfl, note_clean _ _ _ hn⟩
        · exact h2 e he

/-- Nothing recognized gets through: when the guard lets a call through, the walk was complete (no string was left
unread for lack of depth) and no rule fires on any view of any string of the arguments. -/
theorem clean_means_no_rule_fires (c : Catalog) (t : Tree) (h : check c t = .clean) :
    Event.error ∉ walk c.maxDepth 0 [] t ∧
    ∀ path s, Event.str path s ∈ walk c.maxDepth 0 [] t → ∀ v ∈ views s, ∀ r ∈ c.rules, r.fires v = false := by
  obtain ⟨_, hall⟩ := collect_clean c _ _ h
  constructor
  · intro hd
    obtain ⟨_, _, he, _⟩ := hall _ hd
    simp at he
  · intro path s hs v hv r hr
    obtain ⟨_, s', he, hn⟩ := hall _ hs
    simp at he
    rw [← he.2] at hn
    unfold ruleIds at hn
    have := List.flatMap_eq_nil_iff.mp hn v hv
    simp only [fires, List.map_eq_nil_iff, List.filter_eq_nil_iff] at this
    simpa using this r hr

/-- A scan that cannot complete is a refusal, never a pass: whatever was read before, the verdict is not `clean`. -/
theorem scan_error_is_a_refusal (c : Catalog) (t : Tree) (h : Event.error ∈ walk c.maxDepth 0 [] t) :
    check c t ≠ .clean := fun hc => (clean_means_no_rule_fires c t hc).1 h

/-- A refusal writes nothing. -/
theorem refused_write_changes_nothing {S : Type} (c : Catalog) (t : Tree) (write : S → S) (s : S)
    (h : check c t ≠ .clean) : guardedWrite c t write s = (s, check c t) := by
  unfold guardedWrite
  split
  · rename_i hc; exact absurd hc h
  · rfl

/-- The same events up to the contents of the strings: same places, same rules found. -/
def SameFindings (c : Catalog) : List Event → List Event → Prop
  | [], [] => True
  | .error :: es, .error :: es' => SameFindings c es es'
  | .str p s :: es, .str p' s' :: es' => p = p' ∧ ruleIds c s = ruleIds c s' ∧ SameFindings c es es'
  | _, _ => False

/-- The refusal never holds the value: two calls whose strings differ, but where the same rules fire at the same places,
get exactly the same answer. The answer is thus a function of WHERE and WHICH RULE, never of the text. -/
theorem refusal_does_not_reveal_the_value (c : Catalog) (t t' : Tree)
    (h : SameFindings c (walk c.maxDepth 0 [] t) (walk c.maxDepth 0 [] t')) : check c t = check c t' := by
  unfold check
  generalize walk c.maxDepth 0 [] t = es at h
  generalize walk c.maxDepth 0 [] t' = es' at h
  generalize ([] : List Finding) = acc
  induction es generalizing es' acc with
  | nil => cases es' with
    | nil => rfl
    | cons e es' => simp [SameFindings] at h
  | cons e es ih =>
    cases es' with
    | nil => cases e <;> simp [SameFindings] at h
    | cons e' es' =>
      cases e <;> cases e' <;> simp [SameFindings] at h
      · obtain ⟨h1, h2, h3⟩ := h
        subst h1
        simp only [collect, h2]
        split
        · rfl
        · exact ih es' h3 _
      · rfl

/-- Whatever a catalog `c'` refuses, `c` refuses too, when every string clean for `c` is clean for `c'`. -/
theorem refuses_whenever (c c' : Catalog) (hd : c'.maxDepth = c.maxDepth)
    (hmono : ∀ s, ruleIds c s = [] → ruleIds c' s = []) (t : Tree) (h : check c' t ≠ .clean) : check c t ≠ .clean := by
  intro hc
  apply h
  obtain ⟨_, hall⟩ := collect_clean _ _ _ hc
  have : ∀ es : List Event, (∀ e ∈ es, ∃ path s, e = .str path s ∧ ruleIds c s = []) → collect c' es [] = .clean := by
    intro es
    induction es with
    | nil => intro _; rfl
    | cons e es ih =>
      intro hes
      obtain ⟨path, s, he, hn⟩ := hes e List.mem_cons_self
      subst he
      simp only [collect, hmono s hn, note]
      exact ih (fun e he => hes e (List.mem_cons_of_mem _ he))
  unfold check
  rw [hd]
  exact this _ hall

theorem ruleIds_nil {c : Catalog} {s : Text} : ruleIds c s = [] ↔ ∀ v ∈ views s, ∀ r ∈ c.rules, r.fires v = false := by
  unfold ruleIds
  rw [List.flatMap_eq_nil_iff]
  simp [fires, List.filter_eq_nil_iff]

/-- A catalog is a floor: adding rules can only refuse more. -/
theorem more_rules_refuse_more (c : Catalog) (extra : List Rule) (t : Tree) (h : check c t ≠ .clean) :
    check { c with rules := c.rules ++ extra } t ≠ .clean :=
  refuses_whenever { c with rules := c.rules ++ extra } c rfl (fun _ hs => ruleIds_nil.mpr fun v hv r hr =>
    ruleIds_nil.mp hs v hv r (List.mem_append_left _ hr)) t h

theorem scan_look (mode : Resume) (r r' : Rule) (t : Text) (h : r.look = r'.look) (fuel : Nat) :
    scanFrom mode r t fuel 0 = scanFrom mode r' t fuel 0 := by
  suffices ∀ p, scanFrom mode r t fuel p = scanFrom mode r' t fuel p from this 0
  induction fuel with
  | zero => intro p; rfl
  | succ fuel ih => intro p; simp only [scanFrom, h, ih]

/-- The catalog v1 inside a catalog v2 OF THIS MODEL: the same rules, same `look`, without their second scan. -/
def Catalog.floor (c : Catalog) : Catalog := { c with rules := c.rules.map (fun r => { r with resumes := false }) }

/-- In the model, adding second scans to unchanged rules never refuses less: what the floor refuses, v2 refuses. The
product's v2 also changed one acceptance (`url_credentials`, `url_ok`): that change is outside this theorem. -/
theorem v2_keeps_the_v1_floor (c : Catalog) (t : Tree) (h : check c.floor t ≠ .clean) : check c t ≠ .clean :=
  refuses_whenever c c.floor rfl (fun s hs => ruleIds_nil.mpr fun v hv r hr => by
    obtain ⟨r0, hr0, rfl⟩ := List.mem_map.mp hr
    have := ruleIds_nil.mp hs v hv r0 hr0
    have e : scan .afterMatch { r0 with resumes := false } v = scan .afterMatch r0 v := scan_look .afterMatch { r0 with resumes := false } r0 v rfl (v.length + 1)
    simp only [Rule.fires, Bool.or_eq_false_iff] at this ⊢
    exact ⟨e ▸ this.1, by simp⟩) t h

/-- With its second scan, a v2 rule lets through only a candidate that begins inside the label of a rejected one; if
its labels never overlap, nothing it accepts at all. -/
theorem v2_rule_misses_only_inside_labels (c : Catalog) (t : Tree) (h : check c t = .clean) (path : List Part) (s : Text)
    (hs : Event.str path s ∈ walk c.maxDepth 0 [] t) (v : Text) (hv : v ∈ views s) (r : Rule) (hr : r ∈ c.rules)
    (hx : r.resumes = true) (q : Nat) (hq : q ≤ v.length) (ha : accepts r v q = true) :
    ∃ o cand, r.look v o = some cand ∧ cand.accepted = false ∧ o < q ∧ q < cand.labelEnd := by
  have := (clean_means_no_rule_fires c t h).2 path s hs v hv r hr
  simp [Rule.fires, hx] at this
  exact after_label_misses_only_inside_labels r v (by simpa using this.2) q hq ha

/-! ### A fully defined rule: SIMPLIFIED pattern semantics, not the catalog -/
namespace Toy

/-- Value characters: everything but NUL (0) and the space (1). 2 is `/`, 3 is `=`, 10-19 are digits, the others letters. -/
def valueChar (c : Nat) : Bool := 2 ≤ c
def digit (c : Nat) : Bool := 10 ≤ c && c < 20

/-- `<label>=<value>`: one label letter, `=`, then the LONGEST run of at least 3 value characters; accepted when the
value has a digit and does not begin with `/`. -/
def look (label : Nat) (t : Text) (p : Nat) : Option Candidate :=
  match t.drop p with
  | a :: b :: rest =>
    if a = label ∧ b = 3 then
      let v := rest.takeWhile valueChar
      if 3 ≤ v.length then
        some { labelEnd := p + 2, stop := p + 2 + v.length, accepted := v.head? ≠ some 2 && v.any digit }
      else none
    else none
  | _ => none

def rule (id label : Nat) (resumes : Bool := false) : Rule where
  id := id
  resumes := resumes
  look := look label
  progress := by
    intro t p c h
    unfold look at h
    split at h
    · split at h
      · simp only at h
        split at h
        · simp at h; subst h; simp only; omega
        · simp at h
      · simp at h
    · simp at h

/-- Its labels do not overlap (a label letter is not `=`), so `accepted_text_has_no_secret` applies. -/
theorem labels_apart (id label : Nat) (hl : label ≠ 3) (b : Bool) : LabelsApart (rule id label b) := by
  intro t o c h q h1 h2
  simp only [rule, look] at h ⊢
  split at h
  · rename_i a b rest hd
    split at h
    · rename_i hab
      split at h
      · simp at h; subst h
        have hq : q = o + 1 := by
          change q < o + 2 at h2
          omega
        subst hq
        have : t.drop (o + 1) = b :: rest := by
          rw [← List.drop_drop, hd]; rfl
        rw [this]
        cases rest with
        | nil => rfl
        | cons x xs =>
          have hne : ¬ (b = label ∧ x = 3) := fun e => hl (e.1.symm.trans hab.2)
          simp [hne]
      · simp at h
    · simp at h
  · simp at h

theorem toy_accepted_text_has_no_secret (id label : Nat) (hl : label ≠ 3) (t : Text)
    (h : (scan .afterLabel (rule id label) t).hit = none) : ∀ q, q ≤ t.length → accepts (rule id label) t q = false :=
  accepted_text_has_no_secret _ (labels_apart id label hl false) t h

/-! ### Witnesses -/

/-- `A=/cb?A=x12`: the first label takes the whole rest as a path and is rejected. -/
def hidden : Text := [20, 3, 2, 30, 31, 20, 3, 40, 11, 12]

/-- GAP of catalog v1 (audit finding E7): resuming after the whole match misses the secret that the rejected value
hides; resuming after the label finds it. -/
theorem rejected_label_hides_a_secret :
    (scan .afterMatch (rule 1 20) hidden).hit = none ∧ accepts (rule 1 20) hidden 5 = true ∧
    (scan .afterLabel (rule 1 20) hidden).hit = some 5 := by decide

/-- `true`: catalog v2 (both rules have their second scan); `false`: catalog v1. -/
def toyCatalog (v2 : Bool) : Catalog := { rules := [rule 1 20 v2, rule 2 21 v2], maxDepth := 3, maxFindings := 2 }
def leaf (s : Text) : Tree := .node (.cons (.field 1) (.text s) .nil)

theorem witness_clean : check (toyCatalog true) (leaf [20, 3, 30, 31, 32]) = .clean := by decide
/-- `accepted_text_has_no_secret` applied to a text that is let through although it holds a label. -/
theorem witness_nothing_hidden : ∀ q, q ≤ 5 → accepts (rule 1 20) [20, 3, 30, 31, 32] q = false :=
  toy_accepted_text_has_no_secret 1 20 (by decide) [20, 3, 30, 31, 32] (by decide)
theorem witness_detected : check (toyCatalog true) (leaf hidden) =
    .detected [{ path := [.field 1], rule := 1 }] false := by decide
/-- The v1 floor lets `hidden` through, v2 refuses it; `v2_keeps_the_v1_floor` applied to a text the floor refuses. -/
theorem witness_floor : check (toyCatalog false) (leaf hidden) = .clean ∧
    check (toyCatalog true) (leaf [20, 3, 30, 11, 12]) ≠ .clean :=
  ⟨by decide, v2_keeps_the_v1_floor (toyCatalog true) _ (by decide)⟩
/-- With the toy labels, which never overlap, `v2_rule_misses_only_inside_labels` has a premise that cannot hold: a text v2
lets through (`A=cde B=/cc`) holds no accepted candidate at all. `Overlap` below is a rule for which it does hold. -/
def letThrough : Text := [20, 3, 30, 31, 32, 1, 21, 3, 2, 30, 30]
theorem witness_v2_inside : check (toyCatalog true) (leaf letThrough) = .clean ∧
    ∀ q, q ≤ letThrough.length → accepts (rule 1 20 true) letThrough q = false := by
  have hc : check (toyCatalog true) (leaf letThrough) = .clean := by decide
  refine ⟨hc, fun q hq => ?_⟩
  cases h : accepts (rule 1 20 true) letThrough q with
  | false => rfl
  | true =>
    obtain ⟨o, c, h1, _, h3, h4⟩ := v2_rule_misses_only_inside_labels (toyCatalog true) (leaf letThrough) hc
      [.field 1] letThrough (by decide) letThrough (by decide) (rule 1 20 true) List.mem_cons_self rfl q hq h
    have := labels_apart 1 20 (by decide) true letThrough o c h1 q h3 h4
    simp [accepts, this] at h
theorem witness_nul : check (toyCatalog false) (leaf [20, 0, 3, 0, 30, 0, 11, 0, 12, 0]) =
    .detected [{ path := [.field 1], rule := 1 }] false := by decide
theorem witness_too_deep : check (toyCatalog true) (.node (.cons .key (.node (.cons .key (leaf []) .nil)) .nil)) = .clean ∧
    check (toyCatalog true) (.node (.cons .key (.node (.cons .key (.node (.cons .key (leaf []) .nil)) .nil)) .nil)) = .failed := by
  decide
/-- Two different secrets at the same place: the same refusal. -/
theorem witness_same_refusal : SameFindings (toyCatalog true) (walk 3 0 [] (leaf hidden)) (walk 3 0 [] (leaf [20, 3, 40, 12, 13])) ∧
    hidden ≠ [20, 3, 40, 12, 13] := ⟨⟨rfl, by decide, trivial⟩, by decide⟩
/-- Why a linear number of attempts is not a linear time: nested rejected labels read the same tail again and again. The
cost here is the length read; the text is `A=/` repeated. -/
def nested (n : Nat) : Text := (List.replicate n [20, 3, 2]).flatten
def readCost (t : Text) (p : Nat) : Nat := ((look 20 t p).map (fun c => c.stop - p)).getD 1
theorem nested_rejected_labels_cost :
    costFrom (readCost (nested 4)) .afterMatch (rule 1 20) (nested 4) 13 0 = 13 ∧
    costFrom (readCost (nested 8)) .afterMatch (rule 1 20) (nested 8) 25 0 = 25 ∧
    costFrom (readCost (nested 4)) .afterLabel (rule 1 20) (nested 4) 13 0 = 34 ∧
    costFrom (readCost (nested 8)) .afterLabel (rule 1 20) (nested 8) 25 0 = 116 := by decide

end Toy

/-! ### A rule whose labels overlap: the second scan really misses something -/
namespace Overlap

/-- `B` `A` `=` is a label that this rule always rejects (say, a known false positive); `A` `=` alone is the label of
`Toy`, with its acceptance. In `BA=c12` the candidate `A=c12` begins inside the rejected label `BA=`. -/
def look (t : Text) (p : Nat) : Option Candidate :=
  match t.drop p with
  | 21 :: 20 :: 3 :: rest =>
    let v := rest.takeWhile Toy.valueChar
    if 3 ≤ v.length then some { labelEnd := p + 3, stop := p + 3 + v.length, accepted := false } else none
  | _ => Toy.look 20 t p

def rule : Rule where
  id := 3
  resumes := true
  look := look
  progress := by
    intro t p c h
    unfold look at h
    split at h
    · simp only at h
      split at h
      · simp at h; subst h; simp only; omega
      · simp at h
    · exact (Toy.rule 3 20).progress t p c h

def text : Text := [21, 20, 3, 30, 11, 12]
def catalog : Catalog := { rules := [rule], maxDepth := 3, maxFindings := 2 }

/-- `after_label_misses_only_inside_labels` applied where its hypotheses hold: the scan lets `BA=c12` through, yet the rule
accepts a candidate at position 1, which lies inside the rejected label that begins at 0. -/
theorem witness_after_label : (scan .afterLabel rule text).hit = none ∧ accepts rule text 1 = true ∧
    ∃ o c, rule.look text o = some c ∧ c.accepted = false ∧ o < 1 ∧ 1 < c.labelEnd :=
  ⟨by decide, by decide, after_label_misses_only_inside_labels rule text (by decide) 1 (by decide) (by decide)⟩

/-- `v2_rule_misses_only_inside_labels` applied where its hypotheses hold: catalog v2 lets the call through, the rule
accepts at position 1, inside the rejected label `BA=`. -/
theorem witness_v2_misses : check catalog (Toy.leaf text) = .clean ∧
    ∃ o c, rule.look text o = some c ∧ c.accepted = false ∧ o < 1 ∧ 1 < c.labelEnd :=
  ⟨by decide, v2_rule_misses_only_inside_labels catalog (Toy.leaf text) (by decide) [.field 1] text (by decide) text
    (by decide) rule List.mem_cons_self rfl 1 (by decide) (by decide)⟩

end Overlap

end MemoryOS.Guard
