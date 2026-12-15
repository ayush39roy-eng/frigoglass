import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

import { seriousAxeViolations } from '@/test/axe';

import { LEADER_TEAM_LOCK_HINT, RegisterLeaderName, RegisterLeaderSelect } from './register-leader-cell';

/* P66-T04 (ADR 0075): the register's leader cell — "Main +2" with the whole
 * team on hover; the inline single-leader select is locked on a team. */

const TEAM = [
  { engineer_id: 'eng-a', name: 'Anna Ioannou' },
  { engineer_id: 'eng-b', name: 'Ben Rao' },
  { engineer_id: 'eng-c', name: 'Chris Pappas' },
];

const OPTIONS = TEAM.map((m) => ({ id: m.engineer_id, name: m.name ?? '', hub_id: 'hub-1' }));

describe('RegisterLeaderName', () => {
  it('a team of three reads "Anna Ioannou +2"; the full list is the title and the accessible text', async () => {
    const { container } = render(<RegisterLeaderName name="Anna Ioannou" team={TEAM} />);
    const cell = screen.getByTestId('register-leader-team');
    expect(cell).toHaveAttribute('title', 'Leaders: Anna Ioannou (main), Ben Rao, Chris Pappas');
    expect(cell).toHaveTextContent('Anna Ioannou+2');
    expect(screen.getByText('Leaders: Anna Ioannou (main), Ben Rao, Chris Pappas')).toHaveClass('sr-only');
    expect(await seriousAxeViolations(container)).toEqual([]);
  });

  it('a single leader (no team rows, or a team of one) is just the name', () => {
    const { rerender } = render(<RegisterLeaderName name="Anna Ioannou" team={[]} />);
    expect(screen.queryByTestId('register-leader-team')).toBeNull();
    expect(screen.getByText('Anna Ioannou')).toBeInTheDocument();
    rerender(<RegisterLeaderName name="Anna Ioannou" team={TEAM.slice(0, 1)} />);
    expect(screen.queryByText(/\+/)).toBeNull();
  });
});

describe('RegisterLeaderSelect', () => {
  const props = {
    value: 'eng-a',
    servedId: 'eng-a',
    servedName: 'Anna Ioannou',
    options: OPTIONS,
    loading: false,
    changed: false,
    label: 'Cooler A',
    onChange: vi.fn(),
  };

  it('on a team of 2 or more the select is locked with the hint (the team is edited in the Edit form)', () => {
    render(<RegisterLeaderSelect {...props} team={TEAM} />);
    expect(screen.getByTestId('leader-select')).toBeDisabled();
    expect(screen.getByTestId('register-leader-team-lock')).toHaveTextContent(LEADER_TEAM_LOCK_HINT);
  });

  it('a single leader stays editable', () => {
    render(<RegisterLeaderSelect {...props} team={TEAM.slice(0, 1)} />);
    expect(screen.getByTestId('leader-select')).toBeEnabled();
    expect(screen.queryByTestId('register-leader-team-lock')).toBeNull();
  });
});
