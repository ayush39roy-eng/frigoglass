import { describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import axe from 'axe-core';
import * as React from 'react';

import { LeaderTeamPicker } from './leader-team-picker';

/* P66-T04b (ADR 0075): the register grid's compact leader-team picker. */

vi.setConfig({ testTimeout: 30_000 });

const OPTIONS = [
  { id: 'eng-a', name: 'Anna Ioannou', hub_id: 'hub-1' },
  { id: 'eng-b', name: 'Ben Rao', hub_id: 'hub-1' },
  { id: 'eng-c', name: 'Chris Pappas', hub_id: 'hub-1' },
  ...Array.from({ length: 7 }, (_, i) => ({ id: `eng-x${String(i)}`, name: `Extra ${String(i)}`, hub_id: 'hub-1' })),
];

async function allAxe(node: Element): Promise<string[]> {
  const r = await axe.run(node, { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } }, resultTypes: ['violations'] });
  return r.violations.map((v) => `${v.id} (${v.impact ?? '?'})`);
}

function Harness({ initial, onChange }: { initial: string[] | null; onChange?: (next: string[]) => void }) {
  const [value, setValue] = React.useState<string[] | null>(initial);
  return (
    <LeaderTeamPicker
      value={value}
      onChange={(next) => {
        setValue(next);
        onChange?.(next);
      }}
      options={OPTIONS}
      loading={false}
      served={[{ engineer_id: 'eng-gone', name: 'Old Leader' }]}
      label="Cooler A"
    />
  );
}

describe('LeaderTeamPicker', () => {
  it('the trigger reads "Main +N" and names the whole team', () => {
    render(<Harness initial={['eng-b', 'eng-a', 'eng-c']} />);
    const trigger = screen.getByTestId('leader-team-picker');
    expect(trigger).toHaveTextContent('Ben Rao +2');
    expect(trigger).toHaveAccessibleName('Leaders of Cooler A: Ben Rao (main), Anna Ioannou, Chris Pappas');
    expect(trigger).toHaveAttribute('title', 'Leaders: Ben Rao (main), Anna Ioannou, Chris Pappas');
  });

  it('ticking keeps the order of the picks; the first is Main; "Make main" moves one to the front; unticking removes', async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<Harness initial={[]} onChange={onChange} />);
    expect(screen.getByTestId('leader-team-picker')).toHaveTextContent('Unassigned');
    await user.click(screen.getByTestId('leader-team-picker'));
    const pop = await screen.findByTestId('leader-team-picker-popover');
    await user.click(within(pop).getByRole('checkbox', { name: 'Chris Pappas' }));
    await user.click(within(pop).getByRole('checkbox', { name: 'Anna Ioannou' }));
    expect(onChange).toHaveBeenLastCalledWith(['eng-c', 'eng-a']);
    const order = within(pop).getByRole('list', { name: 'Leader order' });
    expect(within(order).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      expect.stringMatching(/^1\.Chris PappasMain/),
      expect.stringMatching(/^2\.Anna Ioannou/),
    ]);
    await user.click(within(pop).getByRole('button', { name: 'Make Anna Ioannou the main leader' }));
    expect(onChange).toHaveBeenLastCalledWith(['eng-a', 'eng-c']);
    await user.click(within(pop).getByRole('checkbox', { name: 'Anna Ioannou' }));
    expect(onChange).toHaveBeenLastCalledWith(['eng-c']);
    await user.click(within(pop).getByRole('button', { name: 'Clear (Unassigned)' }));
    expect(onChange).toHaveBeenLastCalledWith([]);
  });

  it('keyboard: Enter opens, Space ticks, Escape closes back to the trigger', async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<Harness initial={['eng-a']} onChange={onChange} />);
    const trigger = screen.getByTestId('leader-team-picker');
    trigger.focus();
    await user.keyboard('{Enter}');
    const pop = await screen.findByTestId('leader-team-picker-popover');
    within(pop).getByRole('checkbox', { name: 'Ben Rao' }).focus();
    await user.keyboard(' ');
    expect(onChange).toHaveBeenLastCalledWith(['eng-a', 'eng-b']);
    await user.keyboard('{Escape}');
    expect(screen.queryByTestId('leader-team-picker-popover')).toBeNull();
    expect(trigger).toHaveFocus();
  });

  it('at 8 leaders the unticked engineers are disabled; a served member off the list stays listed', async () => {
    const user = userEvent.setup();
    const eight = ['eng-gone', ...OPTIONS.slice(0, 7).map((e) => e.id)];
    render(<Harness initial={eight} />);
    await user.click(screen.getByTestId('leader-team-picker'));
    const pop = await screen.findByTestId('leader-team-picker-popover');
    expect(within(pop).getByRole('checkbox', { name: 'Old Leader' })).toBeChecked();
    expect(within(pop).getByRole('checkbox', { name: OPTIONS[7]!.name })).toBeDisabled();
    expect(within(pop).getByRole('checkbox', { name: 'Anna Ioannou' })).toBeEnabled();
    expect(within(pop).getByTestId('leader-team-picker-count')).toHaveTextContent('Up to 8 leaders');
  });

  it('axe, every impact: closed and open with a team: 0 violations', async () => {
    const user = userEvent.setup();
    const { container } = render(<Harness initial={['eng-a', 'eng-b']} />);
    expect(await allAxe(container)).toEqual([]);
    await user.click(screen.getByTestId('leader-team-picker'));
    expect(await allAxe(await screen.findByTestId('leader-team-picker-popover'))).toEqual([]);
  });
});
