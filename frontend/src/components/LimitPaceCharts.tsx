import type {
  AccountLabel,
  AccountWeeklyLimits,
  UsageSnapshotTrend,
} from "../api/types";
import { isWeeklyScope, visibleSnapshots } from "../lib/format";
import { LimitPaceChart } from "./LimitPaceChart";
import { accountColor } from "./shared/accountSplit";

interface LimitPaceChartsProps {
  snapshots: UsageSnapshotTrend[];
  accounts: AccountLabel[];
  /** The account the dashboard is limited to; null for all of them. */
  selectedAccount: string | null;
  weeklyByAccount: AccountWeeklyLimits[];
}

// One section per limit (session, week), side by side; they stack on a narrow screen. With all
// accounts selected, the weekly chart is the logged-in account's, labelled in its chart colour; an
// account that is not logged in is read only while it is, so its chart is shown when that account
// is selected on its own.
export function LimitPaceCharts({
  snapshots,
  accounts,
  selectedAccount,
  weeklyByAccount,
}: LimitPaceChartsProps) {
  const visible = visibleSnapshots(snapshots);
  const split =
    selectedAccount === null &&
    accounts.length > 1 &&
    weeklyByAccount.length > 0;
  const charts = split
    ? [
        ...visible
          .filter((s) => !isWeeklyScope(s.scope))
          .map((snapshot) => ({
            key: snapshot.scope,
            snapshot,
            account: undefined,
          })),
        ...accounts
          .flatMap((account, index) => {
            if (!account.is_current) return [];
            const own = weeklyByAccount.find(
              (entry) => entry.account_uuid === account.account_uuid,
            );
            return visibleSnapshots(own?.snapshots ?? [])
              .filter((s) => isWeeklyScope(s.scope))
              .map((snapshot) => ({
                account,
                snapshot,
                color: accountColor(index),
              }));
          })
          .map(({ account, snapshot, color }) => ({
            key: `${account.account_uuid}:${snapshot.scope}`,
            snapshot,
            account: { label: account.label, color },
          })),
      ]
    : visible.map((snapshot) => ({
        key: snapshot.scope,
        snapshot,
        account: undefined,
      }));
  if (charts.length === 0) return null;

  return (
    <div className="mb-8 grid gap-6 lg:grid-cols-2 [&>*]:min-w-0">
      {charts.map(({ key, snapshot, account }) => (
        <LimitPaceChart key={key} snapshot={snapshot} account={account} />
      ))}
    </div>
  );
}
