import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';

import { seriousAxeViolations } from '@/test/axe';

import { RegisterLeaderName } from './register-leader-cell';

/* P66-T04 (ADR 0075): the register's leader read cell — "Main +2" with the
 * whole team on hover. (The edit cell is `leader-team-picker.p66.test.tsx`.) */

const TEAM = [
  { engineer_id: 'eng-a', name: 'Anna Ioannou' },
  { engineer_id: 'eng-b', name: 'Ben Rao' },
  { engineer_id: 'eng-c', name: 'Chris Pappas' },
];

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
