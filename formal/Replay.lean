/-
4.5.0, Lot 8. Plays recorded traces in the models: one command per input line, one answer per line.

`lean --run Replay.lean < traces > answers`. The same traces are played in the Python code by `conformance/`, which
writes its answers in the same form. Nothing is proved here: this file only decodes, calls the model and prints.
Nothing here escapes the kernel nor replaces a definition by other code: what runs is the definition that was proved
(`check_formal.py` asks Lean to confirm it).
-/
import MemoryOS

namespace MemoryOS.Replay

abbrev P := StateT (List String) (Except String)

def tok : P String := do
  match ← get with
  | [] => throw "unexpected end of line"
  | t :: ts => set ts; pure t

def int : P Int := do
  let t ← tok
  match t.toInt? with
  | some i => pure i
  | none => throw s!"not an integer: {t}"

def nat : P Nat := do return (← int).toNat

/-- `x` is none. -/
def opt {α} (p : P α) : P (Option α) := do
  match ← get with
  | "x" :: ts => set ts; pure none
  | _ => some <$> p

def many {α} (p : P α) : P (List α) := do
  let n ← nat
  (List.range n).mapM (fun _ => p)

def flag : P Bool := do return (← nat) = 1

/-! ### Printing -/

def showList {α} (f : α → String) (l : List α) : String := "[" ++ String.intercalate "," (l.map f) ++ "]"
def showOpt {α} (f : α → String) : Option α → String | none => "x" | some a => f a

def showStatus : Status → String | .opened => "open" | .blocked => "blocked" | .done => "done"

def showTask (v : TaskVersion) : String :=
  let t := v.task
  s!"{t.id}/{v.rev} p{t.project} {t.title} {showStatus t.status} {showOpt toString t.owner} {t.nextAction} \
{showOpt toString t.blockedReason} {showOpt toString t.resolution} {showList toString t.evidence}"

def showBlock (v : BlockVersion) : String :=
  s!"{v.seq} {showOpt toString v.target} {v.name} {v.text} {showList toString v.evidence}"

def showTag : Etag → String
  | .tag s e c (.task i) r => s!"t:{s}:{e}:{c}:t{i}:{r}"
  | .tag s e c (.block i) r => s!"t:{s}:{e}:{c}:b{i}:{r}"
  | .junk n => s!"j:{n}"
  | .alien i => s!"a:{i}"

def showCode : Code → String
  | .revisionConflict => "revision_conflict" | .identityChanged => "identity_changed" | .notFound => "not_found"
  | .invalidTransition => "invalid_transition" | .reopenRequired => "reopen_required" | .blockTooLarge => "block_too_large"

def showRes : Res → String
  | .task v u => s!"task {if u then "same" else "new"} {showTask v}"
  | .block q u => s!"block {if u then "same" else "new"} {q}"
  | .legacy t => s!"legacy {t}"
  | .refused c t => s!"refused {showCode c} {showOpt showTag t}"

def showReply : Reply Res → String
  | .done r => "done " ++ showRes r
  | .conflict => "request_conflict"
  | .noReplay => "implicit_no_replay"
  | .failed => "failed"
  | .purged => "request_purged"

def showStatusReply : StatusReply → String
  | .notFound => "not_found" | .conflict => "conflict" | .completed r => "completed " ++ showRes r
  | .noResult => "unknown" | .purged => "purged"

def dumpWork (s : WorkSys) : String :=
  s!"epoch={s.dom.epoch} tasks={String.intercalate ";" (s.dom.tasks.reverse.map showTask)} \
blocks={String.intercalate ";" (s.dom.blocks.reverse.map showBlock)} counter={s.counter} receipts=" ++
  showList (fun (r : Receipt Request Res) => s!"{r.seq}:{showOpt toString r.key.scope}:{r.key.rid}:{if r.explicit then "e" else "i"}{if r.purged then "p" else ""}") s.receipts

/-! ### Reading operations -/

def etag : P Etag := do
  match ← tok with
  | "t" => return .tag (← nat) (← nat) (← nat) (.task (← nat)) (← nat)
  | "b" => return .tag (← nat) (← nat) (← nat) (.block (← nat)) (← nat)
  | "j" => return .junk (← nat)
  | "a" => return .alien (← nat)
  | t => throw s!"tag? {t}"

def status : P Status := do
  match ← tok with
  | "open" => pure .opened | "blocked" => pure .blocked | "done" => pure .done
  | t => throw s!"status? {t}"

/-- `-` is an absent field. -/
def field {α} (p : P α) : P (Option α) := do
  match ← get with
  | "-" :: ts => set ts; pure none
  | _ => some <$> p

def patch : P Patch := do
  return { title := ← field nat, status := ← field status, owner := ← field (opt nat), nextAction := ← field nat,
           blockedReason := ← field (opt nat), resolution := ← field (opt nat), reopen := ← flag }

def op : P Op := do
  match ← tok with
  | "create" => return .create (← nat) (← nat) (← nat) (← opt nat) (← nat) (← many nat)
  | "update" => return .update (← nat) (← nat) (← etag) (← patch) (← field (many nat)) (← nat)
  | "cas" => return .blockCas (← opt nat) (← nat) (← opt etag) (← nat) (← field (many nat)) (← nat)
  | "set" => return .blockSet (← opt nat) (← nat) (← nat) (← flag)
  | "raise" => return .raising (← nat) (← nat)
  | t => throw s!"operation? {t}"

def request : P Request := do
  let variant ← nat
  let sentProject ← nat
  return { op := ← op, sentProject, variant }

open MemoryOS.Temporal in
def fact : P Fact := do
  let id ← nat
  let project ← nat
  let isFact ← flag
  let text ← nat
  let start ← int
  let legacy ← flag
  let fin ← opt int
  let closedBy ← opt nat
  let ident ← opt (do return { subject := ← nat, predicate := ← nat, single := ← flag : Ident })
  let replaces ← many nat
  let deleted ← flag
  let created ← int
  return { id, project, isFact, text, start, legacy, fin, closedBy, ident, replaces, deleted, created }

open MemoryOS.Temporal in
def showFact (f : Fact) : String :=
  s!"{f.id}:{f.start}:{showOpt toString f.fin}:{showOpt toString f.closedBy}:{if f.deleted then "d" else "l"}"

def sorted (l : List Nat) : List Nat := l.mergeSort
def showPairs (l : List (Nat × Nat)) : String :=
  showList (fun (p : Nat × Nat) => s!"{p.1}>{p.2}") (l.mergeSort (fun a b => a.1 < b.1 || (a.1 = b.1 && a.2 ≤ b.2)))

open MemoryOS.Temporal in
def showAdded : Added → String
  | .added ps => "added " ++ showPairs ps
  | .deduped i => s!"deduped {i}"
  | .refused r => "refused " ++ match r with
    | .duplicateId => "duplicate_id" | .emptyWindow => "empty_window" | .badTarget => "bad_target"
    | .notLater => "not_later" | .targetEnded => "target_ended" | .tooManyImpacts => "too_many_impacts"

open MemoryOS.Guard in
def part : P Part := do
  match ← tok with
  | "f" => return .field (← nat)
  | "i" => return .index (← nat)
  | "k" => return .key
  | t => throw s!"part? {t}"

open MemoryOS.Guard in
mutual
/-- A tree, read with `fuel` levels at most (the number of tokens of the line is enough). -/
def tree : Nat → P Tree
  | 0 => throw "tree too deep"
  | fuel + 1 => do
    match ← tok with
    | "s" => return .text (← many nat)
    | "o" => return .other
    | "e" => return .broken
    | "n" => return .node (← forest fuel (← nat))
    | t => throw s!"tree? {t}"
def forest : Nat → Nat → P Forest
  | _, 0 => return .nil
  | fuel, n + 1 => do
    let p ← part
    let t ← tree fuel
    return .cons p t (← forest fuel n)
end

open MemoryOS.Guard in
def showPart : Part → String | .field n => s!"f{n}" | .index n => toString n | .key => "<key>"

open MemoryOS.Guard in
def showVerdict : Verdict → String
  | .clean => "clean"
  | .failed => "secret_scan_failed"
  | .detected fs t => s!"secret_detected {t} " ++
      showList (fun (f : Finding) => String.intercalate "." (f.path.map showPart) ++ s!":{f.rule}") fs

structure World where
  limit : Nat := 256
  work : WorkSys := { dom := Store.fresh 7, receipts := [], counter := 0 }
  mem : Temporal.Mem := []
  guard : Guard.Catalog := { rules := [], maxDepth := 64, maxFindings := 32 }

def command (w : World) : P (World × String) := do
  match ← tok with
  -- work state
  | "W" => do
    let limit ← nat
    return ({ w with limit, work := { dom := Store.fresh 7, receipts := [], counter := 0 } }, "start")
  | "Q" => do
    let k : Key := { scope := ← opt nat, rid := ← nat }
    let explicit ← flag
    let fault ← flag
    let r ← request
    let (s, a) := if fault then exec canonical w.limit w.work k explicit r (fun _ => none)
      else submit w.limit w.work k explicit r
    return ({ w with work := s }, showReply a)
  -- The same call while the engine is still loading (Lot 2): its receipt only, the action never runs.
  | "Y" => do
    let k : Key := { scope := ← opt nat, rid := ← nat }
    let explicit ← flag
    let _ ← flag
    let r ← request
    let (s, a) := exec canonical w.limit w.work k explicit r (fun _ => none)
    return ({ w with work := s }, showReply a)
  | "S" => do
    let k : Key := { scope := ← opt nat, rid := ← nat }
    return (w, showStatusReply (requestStatus w.work k (← request)))
  -- The engine is closed (an implicit receipt, in its internal scope 99) and opened again.
  | "O" => do
    let k : Key := { scope := some 99, rid := ← nat }
    let (s, _) := submit w.limit w.work k false { op := .flush, sentProject := 0, variant := 0 }
    return ({ w with work := s }, "reopened")
  | "D" => return (w, dumpWork w.work)
  -- A pure read (task, block, search): nothing changes, no receipt.
  | "R" => return (w, "read")
  -- `purge --project p`, rows only (Lot 5).
  | "P" => do
    let p ← nat
    return ({ w with work := purgeSys p w.work }, "purged")
  -- facts
  | "T" => return ({ w with mem := [] }, "start")
  | "A" => do
    let (m, a) := Temporal.add w.mem (← fact)
    return ({ w with mem := m }, showAdded a)
  | "F" => do
    let i ← nat
    let p ← nat
    let known := w.mem.any (fun f => f.id = i && f.project = p && !f.deleted)
    return ({ w with mem := Temporal.forget w.mem i p }, s!"forgotten {known}")
  | "V" => return (w, showList toString (sorted (Temporal.view w.mem (← nat) (← int))))
  | "L" => do
    let f ← fact
    return ({ w with mem := w.mem ++ [f] }, "loaded")
  | "Z" => do
    let p ← opt nat
    let sel : Temporal.Fact → Bool := match p with
      | none => fun _ => true
      | some i => match Temporal.find w.mem i with | none => fun _ => false | some n => Temporal.focus n
    return ({ w with mem := Temporal.sweep sel w.mem }, showPairs (Temporal.impacts sel w.mem))
  | "E" => return (w, showList showFact (w.mem.mergeSort (fun a b => a.id ≤ b.id)))
  -- guard
  | "G" => do
    let maxDepth ← nat
    let maxFindings ← nat
    let rules ← many (do return Guard.Toy.rule (← nat) (← nat) (← flag))
    return ({ w with guard := { rules, maxDepth, maxFindings } }, "start")
  | "K" => return (w, showVerdict (Guard.check w.guard (← tree (← get).length)))
  | t => throw s!"command? {t}"

def whole (w : World) : P (World × String) := do
  let r ← command w
  if (← get).isEmpty then pure r else throw "trailing tokens"

/-- One line after the other, until the end of the input (at most 2^40 lines). -/
def loop (h out : IO.FS.Stream) : IO Unit := do
  let mut w : World := {}
  for n in [1:2 ^ 40] do
    let line ← h.getLine
    if line.isEmpty then return
    let toks := (line.trimAscii.toString.splitOn " ").filter (· ≠ "")
    match (whole w).run toks with
    | .ok ((w', s), _) => out.putStrLn s; w := w'
    | .error e => throw (IO.userError s!"line {n}: {e}: {line}")

end MemoryOS.Replay

def main : IO Unit := do MemoryOS.Replay.loop (← IO.getStdin) (← IO.getStdout)
