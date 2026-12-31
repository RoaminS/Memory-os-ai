/-
4.5.0, Lot 8. The request layer: one durable receipt per (scope, request id).

Models `MemoryV4._sql_mutation` (memory.py) and `SQLiteRequests.lookup/complete` (sqlite_engine.py), SQLite backend.
The domain `D` (tasks, blocks), the request `P` and the result `R` are parameters. Two abstractions:
* `fp : P -> F` is the fingerprint. In the code it is SHA-256 of the canonical JSON of the validated arguments; "another
  content has another fingerprint" is the collision-freedom of SHA-256: an explicit hypothesis below, not a theorem;
* one request is atomic: an action that raises, or a fault before COMMIT, is `none` and gives back the old state. That
  SQLite really rolls back is an assumption; the conformance bench injects such faults in the real engine.
-/
namespace MemoryOS

/-- (scope, request id): `UNIQUE(scope, request_id)` of `request_receipts`. -/
structure Key where
  scope : Option Nat
  rid : Nat
deriving DecidableEq, Repr

structure Receipt (P R : Type) where
  key : Key
  request : P
  /-- `false`: the caller gave no request id, the server drew one; such a receipt keeps no result. -/
  explicit : Bool
  result : R
  seq : Nat
  /-- 4.5.0 (Lot 5): the content of the request was physically purged; the receipt stays, without its result. -/
  purged : Bool := false

/-- Whole state: the domain, the receipts (oldest first) and `receipt_counter`. -/
structure Sys (D P R : Type) where
  dom : D
  receipts : List (Receipt P R)
  counter : Nat

inductive Reply (R : Type) where
  | done (r : R)
  /-- `RequestConflictError`: id already used for another request in this scope. -/
  | conflict
  /-- `RequestConflictError`: the receipt is implicit and has no result to replay. -/
  | noReplay
  /-- The action raised, or a fault came before COMMIT: full rollback, no receipt. -/
  | failed
  /-- `request_purged`: applied once, then purged; never replayed, never applied again. -/
  | purged
deriving DecidableEq, Repr

variable {D P R F : Type}

def lookup (rs : List (Receipt P R)) (k : Key) : Option (Receipt P R) :=
  rs.find? (fun r => r.key = k)

/-- Drops the `n` oldest implicit receipts; an explicit receipt is never dropped. -/
def dropOldest : Nat → List (Receipt P R) → List (Receipt P R)
  | 0, rs => rs
  | _ + 1, [] => []
  | n + 1, r :: rs => if r.explicit then r :: dropOldest (n + 1) rs else dropOldest n rs

def implicitCount (rs : List (Receipt P R)) : Nat := rs.countP (fun r => !r.explicit)

/-- The retention of `SQLiteRequests.complete`: keep the `keep` newest implicit receipts and every explicit one. -/
def retain (keep : Nat) (rs : List (Receipt P R)) : List (Receipt P R) :=
  dropOldest (implicitCount rs - keep) rs

/-- `_sql_mutation`. `limit` is `IMPLICIT_RECEIPT_LIMIT` (256 in the product; at least 1). -/
def exec [DecidableEq F] (fp : P → F) (limit : Nat) (s : Sys D P R) (k : Key) (explicit : Bool) (p : P)
    (act : D → Option (D × R)) : Sys D P R × Reply R :=
  match lookup s.receipts k with
  | some r =>
    if r.purged then (s, .purged)
    else if fp r.request ≠ fp p then (s, .conflict)
    else if r.explicit then (s, .done r.result) else (s, .noReplay)
  | none =>
    match act s.dom with
    | none => (s, .failed)
    | some (d, res) =>
      ({ dom := d
         receipts := retain (limit - if explicit then 0 else 1) s.receipts ++
           [{ key := k, request := p, explicit := explicit, result := res, seq := s.counter + 1 }]
         counter := s.counter + 1 }, .done res)

/-- Any later request, with any action: the future of a store. -/
structure Call (D P R : Type) where
  key : Key
  explicit : Bool
  request : P
  act : D → Option (D × R)

def run [DecidableEq F] (fp : P → F) (limit : Nat) : Sys D P R → List (Call D P R) → Sys D P R
  | s, [] => s
  | s, c :: cs => run fp limit (exec fp limit s c.key c.explicit c.request c.act).1 cs

/-! ### Retention never touches an explicit receipt -/

theorem lookup_dropOldest (n : Nat) (rs : List (Receipt P R)) (k : Key) (r : Receipt P R)
    (h : lookup rs k = some r) (hx : r.explicit = true) : lookup (dropOldest n rs) k = some r := by
  induction rs generalizing n with
  | nil => simp [lookup] at h
  | cons a rs ih =>
    cases n with
    | zero => exact h
    | succ n =>
      unfold lookup at h ih ⊢
      unfold dropOldest
      by_cases hk : a.key = k
      · simp [hk] at h
        subst h
        simp [hx, hk]
      · simp [hk] at h
        split
        · simp [hk]; exact ih _ h
        · exact ih _ h

theorem implicitCount_dropOldest (n : Nat) (rs : List (Receipt P R)) :
    implicitCount (dropOldest n rs) = implicitCount rs - n := by
  induction rs generalizing n with
  | nil => cases n <;> simp [dropOldest, implicitCount]
  | cons a rs ih =>
    cases n with
    | zero => simp [dropOldest]
    | succ n =>
      unfold dropOldest
      split
      · rename_i hx
        have := ih (n + 1)
        simp [implicitCount, hx] at this ⊢
        exact this
      · rename_i hx
        have := ih n
        simp [implicitCount, hx] at this ⊢
        omega

theorem lookup_exec [DecidableEq F] (fp : P → F) (limit : Nat) (s : Sys D P R) (c : Call D P R) (k : Key) (r : Receipt P R)
    (h : lookup s.receipts k = some r) (hx : r.explicit = true) :
    lookup (exec fp limit s c.key c.explicit c.request c.act).1.receipts k = some r := by
  unfold exec
  split
  · (repeat' split) <;> exact h
  · split
    · exact h
    · have := lookup_dropOldest
        (implicitCount s.receipts - (limit - if c.explicit then 0 else 1)) s.receipts k r h hx
      unfold lookup at this ⊢
      simp only [retain, List.find?_append, this, Option.some_or]

/-! ### Public theorems -/

/-- Idempotence, stated with its real hypothesis: AS LONG AS the explicit receipt is in the store, and not purged, the
same request
(same fingerprint) with the same id gives back the recorded result, changes nothing and never runs its action. -/
theorem replay_while_receipt_exists [DecidableEq F] (fp : P → F) (limit : Nat) (s : Sys D P R) (k : Key) (r : Receipt P R)
    (h : lookup s.receipts k = some r) (hx : r.explicit = true) (hn : r.purged = false) (p : P)
    (hp : fp p = fp r.request) (x : Bool) (act : D → Option (D × R)) : exec fp limit s k x p act = (s, .done r.result) := by
  simp [exec, h, hx, hp, hn]

/-- The retention of implicit receipts never removes an explicit one, whatever is executed next. -/
theorem explicit_receipt_persists [DecidableEq F] (fp : P → F) (limit : Nat) (s : Sys D P R) (cs : List (Call D P R)) (k : Key)
    (r : Receipt P R) (h : lookup s.receipts k = some r) (hx : r.explicit = true) :
    lookup (run fp limit s cs).receipts k = some r := by
  induction cs generalizing s with
  | nil => exact h
  | cons c cs ih => exact ih _ (lookup_exec fp limit s c k r h hx)

/-- An acknowledged explicit request has an explicit receipt holding exactly that request and that result. -/
theorem done_has_receipt [DecidableEq F] (fp : P → F) (limit : Nat) (s s' : Sys D P R) (k : Key) (p : P) (res : R)
    (act : D → Option (D × R)) (h : exec fp limit s k true p act = (s', .done res)) :
    ∃ r, lookup s'.receipts k = some r ∧ r.explicit = true ∧ fp r.request = fp p ∧ r.result = res ∧
      r.purged = false := by
  unfold exec at h
  split at h
  · rename_i r hl
    split at h
    · simp at h
    · rename_i hn
      split at h
      · simp at h
      · split at h
        · rename_i hp hx
          simp at h hp
          exact ⟨r, h.1 ▸ hl, hx, hp, h.2, by simpa using hn⟩
        · simp at h
  · rename_i hl
    split at h
    · simp at h
    · rename_i d r' ha
      simp at h
      obtain ⟨h1, h2⟩ := h
      subst h1; subst h2
      refine ⟨{ key := k, request := p, explicit := true, result := r', seq := s.counter + 1 }, ?_, rfl, rfl, rfl, rfl⟩
      have hnone : ∀ (n : Nat) (rs : List (Receipt P R)), lookup rs k = none → lookup (dropOldest n rs) k = none := by
        intro n rs
        induction rs generalizing n with
        | nil => intro h; cases n <;> exact h
        | cons a rs ih =>
          intro h
          cases n with
          | zero => exact h
          | succ n =>
            unfold lookup at h ih ⊢
            simp at h
            unfold dropOldest
            split
            · simp [h.1]; simpa using ih (n + 1) (by simpa using h.2)
            · exact ih n (by simpa using h.2)
      have hn := hnone (implicitCount s.receipts - limit) s.receipts hl
      unfold lookup at hn ⊢
      simp [retain, List.find?_append, hn]

/-- Exact replay: after an acknowledged explicit request, and after anything else, the same request with the same id
gives the same result and leaves the whole state unchanged, even if the action would now behave differently. The
hypothesis "the receipt exists" is discharged inside the model by `explicit_receipt_persists`; outside the model it
remains: a receipt removed by another path (restored backup, purge, manual edit) is not replayed. -/
theorem exact_replay [DecidableEq F] (fp : P → F) (limit : Nat) (s s' : Sys D P R) (k : Key) (p p' : P)
    (same : fp p' = fp p) (res : R) (act act' : D → Option (D × R)) (cs : List (Call D P R))
    (h : exec fp limit s k true p act = (s', .done res)) :
    exec fp limit (run fp limit s' cs) k true p' act' = (run fp limit s' cs, .done res) := by
  obtain ⟨r, hl, hx, hp, hr, hn⟩ := done_has_receipt fp limit s s' k p res act h
  have := replay_while_receipt_exists fp limit (run fp limit s' cs) k r
    (explicit_receipt_persists fp limit s' cs k r hl hx) hx hn p' (by rw [hp, same]) true act'
  rw [hr] at this
  exact this

/-- Same id, other content: refused, whatever happened in between, and nothing changes. -/
theorem request_conflict_on_divergence [DecidableEq F] (fp : P → F) (limit : Nat) (s s' : Sys D P R) (k : Key) (p q : P) (res : R)
    (act act' : D → Option (D × R)) (cs : List (Call D P R)) (hq : fp q ≠ fp p)
    (h : exec fp limit s k true p act = (s', .done res)) :
    exec fp limit (run fp limit s' cs) k true q act' = (run fp limit s' cs, .conflict) := by
  obtain ⟨r, hl, hx, hp, _, hn⟩ := done_has_receipt fp limit s s' k p res act h
  have hl' := explicit_receipt_persists fp limit s' cs k r hl hx
  simp [exec, hl', hp, Ne.symm hq, hn]

/-- Atomicity of the request layer: every answer other than `done` leaves the WHOLE state unchanged, receipts and
counter included. -/
theorem not_done_changes_nothing [DecidableEq F] (fp : P → F) (limit : Nat) (s : Sys D P R) (k : Key) (x : Bool) (p : P)
    (act : D → Option (D × R)) (h : ∀ r, (exec fp limit s k x p act).2 ≠ .done r) :
    (exec fp limit s k x p act).1 = s := by
  unfold exec at h ⊢
  split <;> rename_i hl <;> simp only [hl] at h
  · (repeat' split) <;> rfl
  · split <;> rename_i ha <;> simp only [ha] at h
    · rfl
    · exact absurd rfl (h _)

/-- The receipt sequence: strictly increasing, never beyond the counter. -/
def Ordered (s : Sys D P R) : Prop :=
  s.receipts.Pairwise (fun a b => a.seq < b.seq) ∧ ∀ r ∈ s.receipts, r.seq ≤ s.counter

theorem dropOldest_sublist (n : Nat) (rs : List (Receipt P R)) : (dropOldest n rs).Sublist rs := by
  induction rs generalizing n with
  | nil => cases n <;> exact List.Sublist.refl _
  | cons a rs ih =>
    cases n with
    | zero => exact List.Sublist.refl _
    | succ n =>
      unfold dropOldest
      split
      · exact (ih _).cons_cons _
      · exact (ih _).cons _

/-- Receipt numbers strictly increase along the life of a store, evictions included: none is ever reused. -/
theorem receipt_sequence_increases [DecidableEq F] (fp : P → F) (limit : Nat) (s : Sys D P R) (cs : List (Call D P R))
    (h : Ordered s) : Ordered (run fp limit s cs) ∧ s.counter ≤ (run fp limit s cs).counter := by
  induction cs generalizing s with
  | nil => exact ⟨h, Nat.le_refl _⟩
  | cons c cs ih =>
    have step : Ordered (exec fp limit s c.key c.explicit c.request c.act).1 ∧
        s.counter ≤ (exec fp limit s c.key c.explicit c.request c.act).1.counter := by
      unfold exec
      split
      · (repeat' split) <;> exact ⟨h, Nat.le_refl _⟩
      · split
        · exact ⟨h, Nat.le_refl _⟩
        · have sub := dropOldest_sublist (implicitCount s.receipts - (limit - if c.explicit then 0 else 1)) s.receipts
          refine ⟨⟨?_, ?_⟩, Nat.le_succ _⟩
          · simp only [retain, List.pairwise_append]
            refine ⟨h.1.sublist sub, List.pairwise_singleton _ _, ?_⟩
            intro a ha b hb
            simp at hb
            have := h.2 a (sub.subset ha)
            simp [hb]; omega
          · intro r hr
            simp only [retain, List.mem_append, List.mem_singleton] at hr
            cases hr with
            | inl hr => have := h.2 r (sub.subset hr); simp; omega
            | inr hr => simp [hr]
    have rest := ih _ step.1
    exact ⟨rest.1, Nat.le_trans step.2 rest.2⟩

/-- At most `limit` implicit receipts after any run (given a limit of at least 1, as in the product). -/
theorem implicit_receipts_bounded [DecidableEq F] (fp : P → F) (limit : Nat) (hlim : 1 ≤ limit) (s : Sys D P R)
    (cs : List (Call D P R)) (h : implicitCount s.receipts ≤ limit) :
    implicitCount (run fp limit s cs).receipts ≤ limit := by
  induction cs generalizing s with
  | nil => exact h
  | cons c cs ih =>
    apply ih
    unfold exec
    split
    · (repeat' split) <;> exact h
    · split
      · exact h
      · have := implicitCount_dropOldest (implicitCount s.receipts - (limit - if c.explicit then 0 else 1)) s.receipts
        unfold implicitCount at this h ⊢
        simp only [retain, implicitCount, List.countP_append, this]
        cases c.explicit <;> simp <;> omega

/-- While the engine is still loading (4.5.0, Lot 2) a mutation is answered from its receipt only: its action never runs.
Whatever the receipts say, nothing changes; a request without a receipt is refused (`failed`), never executed. -/
theorem loading_answers_from_receipts_only [DecidableEq F] (fp : P → F) (limit : Nat) (s : Sys D P R) (k : Key)
    (x : Bool) (p : P) : (exec fp limit s k x p (fun _ => none)).1 = s ∧
    (lookup s.receipts k = none → (exec fp limit s k x p (fun _ => none)).2 = .failed) := by
  unfold exec
  constructor
  · split
    · (repeat' split) <;> rfl
    · rfl
  · intro h; simp [h]

/-! ### Physical purge (4.5.0, Lot 5) -/

/-- What a purge does to the receipts: the chosen ones are blanked (`purged`); none is removed, none is added. -/
def purgeReceipts (sel : Receipt P R → Bool) (rs : List (Receipt P R)) : List (Receipt P R) :=
  rs.map (fun r => if sel r then { r with purged := true } else r)

/-- A request, or a purge: chosen receipts blanked, and ANY new domain (the purge removes what it removes). -/
inductive Event (D P R : Type) where
  | call (c : Call D P R)
  | purge (sel : Receipt P R → Bool) (dom : D)

def step [DecidableEq F] (fp : P → F) (limit : Nat) (s : Sys D P R) : Event D P R → Sys D P R
  | .call c => (exec fp limit s c.key c.explicit c.request c.act).1
  | .purge sel d => { s with dom := d, receipts := purgeReceipts sel s.receipts }

def runEvents [DecidableEq F] (fp : P → F) (limit : Nat) (s : Sys D P R) (es : List (Event D P R)) : Sys D P R :=
  es.foldl (step fp limit) s

/-- `r'` is `r`, possibly purged since. -/
structure Kept (r r' : Receipt P R) : Prop where
  explicit : r'.explicit = r.explicit
  request : r'.request = r.request
  result : r'.result = r.result

theorem lookup_purge (sel : Receipt P R → Bool) (rs : List (Receipt P R)) (k : Key) (r : Receipt P R)
    (h : lookup rs k = some r) : ∃ r', lookup (purgeReceipts sel rs) k = some r' ∧ Kept r r' := by
  unfold lookup purgeReceipts
  rw [List.find?_map]
  have : ((fun r : Receipt P R => decide (r.key = k)) ∘ fun r => if sel r then { r with purged := true } else r) =
      (fun r => decide (r.key = k)) := by
    funext x; simp only [Function.comp]; split <;> rfl
  rw [this]
  unfold lookup at h
  rw [h]
  refine ⟨_, rfl, ?_⟩
  simp only
  split <;> exact ⟨rfl, rfl, rfl⟩

theorem lookup_step [DecidableEq F] (fp : P → F) (limit : Nat) (s : Sys D P R) (e : Event D P R) (k : Key)
    (r : Receipt P R) (h : lookup s.receipts k = some r) (hx : r.explicit = true) :
    ∃ r', lookup (step fp limit s e).receipts k = some r' ∧ Kept r r' := by
  cases e with
  | call c => exact ⟨r, lookup_exec fp limit s c k r h hx, ⟨rfl, rfl, rfl⟩⟩
  | purge sel d => exact lookup_purge sel s.receipts k r h

theorem kept_after_events [DecidableEq F] (fp : P → F) (limit : Nat) (s : Sys D P R) (es : List (Event D P R))
    (k : Key) (r : Receipt P R) (h : lookup s.receipts k = some r) (hx : r.explicit = true) :
    ∃ r', lookup (runEvents fp limit s es).receipts k = some r' ∧ Kept r r' := by
  induction es generalizing s r with
  | nil => exact ⟨r, h, ⟨rfl, rfl, rfl⟩⟩
  | cons e es ih =>
    obtain ⟨r1, h1, k1⟩ := lookup_step fp limit s e k r h hx
    obtain ⟨r2, h2, k2⟩ := ih (step fp limit s e) r1 h1 (k1.explicit.trans hx)
    exact ⟨r2, h2, ⟨k2.explicit.trans k1.explicit, k2.request.trans k1.request, k2.result.trans k1.result⟩⟩

/-- Exactly once, purges included: after an acknowledged explicit request, whatever happens next (other requests,
evictions, physical purges), the same request with the same id never runs again and changes nothing. It gets its first
answer back, or `request_purged` once that answer was purged. -/
theorem never_applied_twice [DecidableEq F] (fp : P → F) (limit : Nat) (s s' : Sys D P R) (k : Key) (p p' : P)
    (same : fp p' = fp p) (res : R) (act act' : D → Option (D × R)) (es : List (Event D P R))
    (h : exec fp limit s k true p act = (s', .done res)) (x : Bool) :
    exec fp limit (runEvents fp limit s' es) k x p' act' = (runEvents fp limit s' es, .done res) ∨
    exec fp limit (runEvents fp limit s' es) k x p' act' = (runEvents fp limit s' es, .purged) := by
  obtain ⟨r, hl, hx, hp, hr, _⟩ := done_has_receipt fp limit s s' k p res act h
  obtain ⟨r', hl', kr⟩ := kept_after_events fp limit s' es k r hl hx
  cases hn : r'.purged
  · left
    have := replay_while_receipt_exists fp limit _ k r' hl' (kr.explicit.trans hx) hn p'
      (by rw [kr.request, hp, same]) x act'
    rw [kr.result, hr] at this
    exact this
  · right
    simp [exec, hl', hn]

/-- The same id with another content is never applied either: `request_conflict`, or `request_purged`. -/
theorem divergence_never_applied [DecidableEq F] (fp : P → F) (limit : Nat) (s s' : Sys D P R) (k : Key) (p q : P)
    (res : R) (act act' : D → Option (D × R)) (es : List (Event D P R)) (hq : fp q ≠ fp p)
    (h : exec fp limit s k true p act = (s', .done res)) (x : Bool) :
    (exec fp limit (runEvents fp limit s' es) k x q act').1 = runEvents fp limit s' es ∧
    ((exec fp limit (runEvents fp limit s' es) k x q act').2 = .conflict ∨
     (exec fp limit (runEvents fp limit s' es) k x q act').2 = .purged) := by
  obtain ⟨r, hl, hx, hp, _, _⟩ := done_has_receipt fp limit s s' k p res act h
  obtain ⟨r', hl', kr⟩ := kept_after_events fp limit s' es k r hl hx
  have hp' : fp r'.request ≠ fp q := by rw [kr.request, hp]; exact Ne.symm hq
  cases hn : r'.purged <;> simp [exec, hl', hn, hp']

/-! ### Witnesses: the hypotheses are satisfiable, and the limits are real -/
namespace Example

/-- A toy domain: a counter; the action adds and answers the new value. -/
def add (n : Nat) : Nat → Option (Nat × Nat) := fun d => some (d + n, d + n)
def empty : Sys Nat Nat Nat := { dom := 0, receipts := [], counter := 0 }
def k1 : Key := { scope := some 1, rid := 1 }
def k2 : Key := { scope := some 1, rid := 2 }
def k3 : Key := { scope := some 1, rid := 3 }
def s1 := (exec id 1 empty k1 true 5 (add 5)).1
/-- One implicit request, then another one: with a limit of 1 the first implicit receipt is evicted. -/
def s2 := (exec id 1 (exec id 1 s1 k2 false 7 (add 7)).1 k3 false 7 (add 7)).1

theorem witness_replay : (exec id 1 s2 k1 true 5 (add 5)).2 = .done 5 ∧ (exec id 1 s2 k1 true 5 (add 5)).1.dom = 19 := by decide
theorem witness_conflict : (exec id 1 s2 k1 true 6 (add 6)).2 = .conflict := by decide
theorem witness_failed : (exec id 1 s2 { scope := none, rid := 9 } true 6 (fun _ => none)).2 = .failed := by decide
theorem witness_ordered : Ordered s2 ∧ implicitCount s2.receipts = 1 := by
  constructor
  · exact ⟨by decide, by decide⟩
  · decide

/-- The theorems themselves applied to this store: every hypothesis is discharged. -/
theorem witness_exact_replay (act : Nat → Option (Nat × Nat)) :
    exec id 1 (run id 1 s1 [⟨k2, false, 7, add 7⟩, ⟨k3, false, 7, add 7⟩]) k1 true 5 act =
      (run id 1 s1 [⟨k2, false, 7, add 7⟩, ⟨k3, false, 7, add 7⟩], .done 5) :=
  exact_replay id 1 empty s1 k1 5 5 rfl 5 (add 5) act _ rfl
theorem witness_divergence (act : Nat → Option (Nat × Nat)) :
    (exec id 1 (run id 1 s1 [⟨k2, false, 7, add 7⟩]) k1 true 6 act).2 = .conflict := by
  rw [request_conflict_on_divergence id 1 empty s1 k1 5 6 5 (add 5) act _ (by decide) rfl]

/-- Why the receipt must exist: an EVICTED implicit id is unknown again, so the same request runs a second time. No
tool returns such an id, and an explicit receipt is never evicted. -/
theorem evicted_implicit_receipt_runs_again :
    (exec id 1 (exec id 1 s1 k2 false 7 (add 7)).1 k2 true 7 (add 7)).2 = .noReplay ∧
    (exec id 1 s2 k2 true 7 (add 7)).2 = .done 26 := by decide

/-- A purge of scope 1 blanks the receipt of request 1: the same request, or another one, is never applied. -/
def s3 := step id 1 s2 (.purge (fun r => r.key.scope = some 1 && r.explicit) 0)
theorem witness_purge : (exec id 1 s3 k1 true 5 (add 5)).2 = .purged ∧ (exec id 1 s3 k1 true 6 (add 6)).2 = .purged ∧
    (exec id 1 s3 k1 true 5 (add 5)).1.dom = 0 := by decide
theorem witness_never_applied_twice (act : Nat → Option (Nat × Nat)) :
    let later := runEvents id 1 s1 [.call ⟨k2, false, 7, add 7⟩, .purge (fun _ => true) 3]
    exec id 1 later k1 true 5 act = (later, .done 5) ∨ exec id 1 later k1 true 5 act = (later, .purged) :=
  never_applied_twice id 1 empty s1 k1 5 5 rfl 5 (add 5) act _ rfl true

theorem witness_loading : (exec id 1 s2 k1 true 5 (fun _ => none)).2 = .done 5 ∧
    (exec id 1 s2 { k1 with rid := 9 } true 5 (fun _ => none)).2 = .failed := by decide

/-- The same id in another scope is another request. -/
theorem other_scope_is_another_request : (exec id 1 s1 { k1 with scope := some 2 } true 5 (add 5)).2 = .done 10 := by decide

end Example
end MemoryOS
