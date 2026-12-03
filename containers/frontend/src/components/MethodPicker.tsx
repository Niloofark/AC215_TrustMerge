import type { Capabilities, FusionMethod, MatchingMethod } from "../api/jobs";
import { CALIBRATED_AFTER_JEV, PUBLIC_JEV_MAX_USD, methodAvailability, usesJev, type Methods } from "../utils/jobs";
import { formatCount } from "../utils/format";

type Option<M extends string> = { value: M; label: string; hint: string };

const MATCHING: Option<MatchingMethod>[] = [
  { value: "splink", label: "Splink", hint: "Statistical matching on the record's fields." },
  { value: "jev", label: "Jev", hint: "A language model judges candidate pairs." },
];
const FUSION: Option<FusionMethod>[] = [
  { value: "tuned", label: "Tuned rules", hint: "Rules tuned on the validation split." },
  { value: "calibrated", label: "Calibrated model", hint: "A model trained to score each candidate value." },
  { value: "jev", label: "Jev", hint: "A language model picks each value." },
];

/** Choose the matching and the fusion method. A method the server can't run is disabled and says why. */
export function MethodPicker({
  capabilities,
  value,
  onChange,
  disabled = false,
}: {
  capabilities?: Capabilities;
  value: Methods;
  onChange: (methods: Methods) => void;
  disabled?: boolean;
}) {
  return (
    <div className="method-picker">
      <Group
        legend="Matching"
        name="matching-method"
        options={MATCHING}
        selected={value.matching}
        disabled={disabled}
        stateOf={(method) => methodAvailability(capabilities, "matching", method)}
        onPick={(matching) => onChange({ ...value, matching })}
      />
      <Group
        legend="Fusion"
        name="fusion-method"
        options={FUSION}
        selected={value.fusion}
        disabled={disabled}
        stateOf={(method) => {
          const state = methodAvailability(capabilities, "fusion", method);
          if (method === "calibrated" && value.matching === "jev") return { available: false, reason: CALIBRATED_AFTER_JEV };
          return state;
        }}
        onPick={(fusion) => onChange({ ...value, fusion })}
      />
      {usesJev(value) && <JevNotice maxRows={capabilities?.jev_max_rows} publicJob={capabilities?.browser_jobs} />}
    </div>
  );
}

function Group<M extends string>({
  legend,
  name,
  options,
  selected,
  disabled,
  stateOf,
  onPick,
}: {
  legend: string;
  name: string;
  options: Option<M>[];
  selected: M;
  disabled: boolean;
  stateOf: (method: M) => { available: boolean; reason?: string | null };
  onPick: (method: M) => void;
}) {
  return (
    <fieldset className="method-group" disabled={disabled}>
      <legend className="label">{legend}</legend>
      {options.map((option) => {
        const state = stateOf(option.value);
        return (
          <label key={option.value} className={`method-option${state.available ? "" : " is-unavailable"}${selected === option.value ? " is-chosen" : ""}`}>
            <input
              type="radio"
              name={name}
              value={option.value}
              checked={selected === option.value}
              disabled={!state.available}
              onChange={() => onPick(option.value)}
            />
            <span className="method-body">
              <span className="method-label">{option.label}</span>{" "}
              <span className="method-hint">{state.available ? option.hint : state.reason ?? "Not available."}</span>
            </span>
          </label>
        );
      })}
    </fieldset>
  );
}

/** Shown when Jev is chosen: what leaves this computer, and the cap on a job's size. */
export function JevNotice({ maxRows, publicJob }: { maxRows?: number; publicJob?: boolean | null }) {
  return (
    <p className="notice notice-warn jev-notice" role="note">
      Jev sends mapped company fields and benchmark records to OpenRouter.
      {publicJob
        ? ` The public worker budgets up to US$${PUBLIC_JEV_MAX_USD.toFixed(2)} per job. A large CSV can reach that budget even within the row limit. Splink matching and tuned rules use no Jev credits.`
        : " Each run has a spending cap."}
      {maxRows ? ` A job that uses Jev takes up to ${formatCount(maxRows)} rows.` : ""}
    </p>
  );
}
