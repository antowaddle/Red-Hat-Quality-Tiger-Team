import { render } from '@testing-library/react';
import ModelPage from '../ModelPage';

describe('ModelPage', () => {
  it('renders the empty state', () => {
    const { getByText } = render(<ModelPage />);
    expect(getByText('No models')).toBeTruthy();
  });
});
