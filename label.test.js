import assert from 'node:assert/strict';
import { test } from 'node:test';
import { matchLabel, labelVotes } from './label.js';

const products = ['French Lavender Essential Oil - 15mL', 'Indian Lavender Essential Oil - 15mL', 'Rose Essential Oil - 15mL',
  'Rosemary Essential Oil - 15mL', 'Rosemary Hair Spray - 100mL', 'Rosehip Oil - 50mL', 'Rose Toner - 100mL', 'Eucalyptus Essential Oil - 15mL',
  'Lavender Foot Bath Salt- 100g', 'Extra Virgin Coconut Oil - 200mL', 'Cold Pressed Coconut Oil- 200mL', 'Sesame Oil- 200mL', 'Sesame Oil- 50mL',
].map(name => ({ name }));
const found = text => matchLabel(text, products).map(match => match.product.name);

test('label words pick the right product among similar names', () => {
  assert.deepEqual(found('THE SLOW LIFE CO.\nIndian\nLAVENDER\nEssential Oil\n15 ml'), ['Indian Lavender Essential Oil - 15mL']);
  assert.deepEqual(found('ROSE ESSENTIAL OIL'), ['Rose Essential Oil - 15mL']);
  assert.deepEqual(found('Rosemary essential oil'), ['Rosemary Essential Oil - 15mL']);
  assert.deepEqual(found('rosehip oil 50ml'), ['Rosehip Oil - 50mL']);
  assert.deepEqual(found('cold pressed coconut oil'), ['Cold Pressed Coconut Oil- 200mL']);
});
test('small misreadings are forgiven', () => {
  assert.deepEqual(found('Eucalvptus Essentiai Oil'), ['Eucalyptus Essential Oil - 15mL']);
});
test('unclear labels give a choice or nothing, never a guess', () => {
  assert.deepEqual(found('Lavender Essential Oil').sort(), ['French Lavender Essential Oil - 15mL', 'Indian Lavender Essential Oil - 15mL']);
  assert.deepEqual(found('Essential Oil 15ml'), []);
  assert.deepEqual(found('Directions for use: store in a cool dry place'), []);
  assert.deepEqual(found('Coconut').sort(), ['Cold Pressed Coconut Oil- 200mL', 'Extra Virgin Coconut Oil - 200mL']);
  assert.deepEqual(found(''), []);
  assert.equal(found('Sesame Oil 50 ml')[0], 'Sesame Oil- 50mL');
});
test('labels that split words match, and a partial match must be seen twice', () => {
  const list = ['Lemongrass Essential Oil', 'Lavender and Horsetail Shampoo', 'Hair Regrowth Oil', 'Green Tea Facewash'].map(name => ({ name }));
  for (const [text, name] of [['Lemon Grass Essential Oil', list[0]], ['Lavender & Horse Tail Shampoo', list[1]], ['Hair Re Growth Oil', list[2]], ['Green Tea Face Wash', list[3]]]) {
    assert.equal(matchLabel(text, list)[0]?.product, name);
  }
  const vote = labelVotes(list);
  assert.deepEqual(vote('emongra'), []);
  assert.deepEqual(vote(''), []);
  assert.deepEqual(vote('emongra').map(match => match.product), [list[0]]);
  assert.deepEqual(vote('Batch 4471'), []); // the label was taken away
  assert.equal(vote('Lavender and Horsetail Shampoo').length, 1);
});
const stall = ['Aloe Calming Body Lotion -60g', 'Aura cleansing Bath Salt - 100g', 'Green Tea Facewash - 100mL', 'Eucalyptus Essential Oil - 15mL',
  'Frankincense Essential Oil - 15mL', 'Rosemary Essential Oil - 15mL', 'Rose Essential Oil - 15mL', 'Rosehip Oil - 50mL', 'Pumpkinseed Oil - 50mL',
  'Pumpkin and Rosehip Body Butter - 30g', 'Tea Tree Essential Oil - 15mL', 'Jasmine Essential Oil - 15mL', 'Peppermint Essential Oil - 15mL',
  'Castor Oil - 50mL', 'Women\'s Bath Powder - 100g', 'Stevia Powder - 100g'].map(name => ({ name }));
const seen = (...looks) => {
  const vote = labelVotes(stall);
  return looks.map(text => vote(text)).at(-1).map(match => match.product.name);
};
test('a name with one end hidden still finds its product', () => {
  // As read from pictures of real labels with a thumb over part of the name.
  assert.deepEqual(seen('Eucaly Essenti', 'Eucaly 5 Essenti:'), ['Eucalyptus Essential Oil - 15mL']);
  assert.deepEqual(seen('emary ntial Oil', 'V emary ntial Oil 3'), ['Rosemary Essential Oil - 15mL']);
  assert.deepEqual(seen('leansing alt a', 'y & alt leansing'), ['Aura cleansing Bath Salt - 100g']);
  assert.deepEqual(seen('rankinc ssentia', 'Frankinc Essentia'), ['Frankincense Essential Oil - 15mL']);
});
test('a cut name that could be two products offers both', () => {
  assert.ok(seen('ose il', 'Rose oil', 'Rose oil').includes('Rosehip Oil - 50mL'));
  assert.ok(seen('ose il', 'Rose oil', 'Rose oil').includes('Rose Essential Oil - 15mL'));
  assert.deepEqual(seen('umpkin il', 'Pumpkin oil').sort(), ['Pumpkin and Rosehip Body Butter - 30g', 'Pumpkinseed Oil - 50mL']);
});
