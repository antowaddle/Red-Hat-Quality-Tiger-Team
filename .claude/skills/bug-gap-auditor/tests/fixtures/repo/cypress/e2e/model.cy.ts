describe('model serving', () => {
  it('lists inference services', () => {
    cy.visit('/modelServing');
    cy.get('[data-testid="isvc-table"]').should('exist');
  });
});
